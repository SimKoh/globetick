/* Sync-Server für Globetick und andere eigene Apps (Cloudflare Worker + D1).
 *
 * Konto: Benutzername + Passwort. Das Passwort verlässt das Gerät nie: die App leitet daraus mit
 * PBKDF2 (310.000 Runden) einen Schlüssel ab und schickt nur diesen. Der Server speichert davon
 * nur einen gesalzenen SHA-256-Hash. So bleibt der Server im kostenlosen Tarif (10 ms CPU) schnell.
 *
 * Daten: je Konto und App ein JSON-Dokument mit Versionsnummer (gegen gleichzeitiges Überschreiben).
 *
 * API (JSON, Anmeldung per "Authorization: Bearer <token>"):
 *   POST   /signup        {user, key}          -> {token, user}
 *   POST   /login         {user, key}          -> {token, user}
 *   POST   /logout                              -> {ok}
 *   GET    /data/:app                           -> {ver, doc, updated}   (doc ist null, wenn leer)
 *   PUT    /data/:app     {ifVer, doc}          -> {ver}  oder 409 {ver, doc} bei neuerer Version
 *   DELETE /account                             -> {ok}   (löscht Konto, Sitzungen und alle Daten)
 *   GET    /health                              -> {ok}
 *
 * Einrichtung: D1-Datenbank als Binding "DB" verbinden. Tabellen legt der Worker selbst an.
 * Weitere erlaubte Webseiten unten in ORIGINS eintragen.
 */
const ORIGINS = ['https://simkoh.github.io', 'http://localhost:8000', 'http://127.0.0.1:8000'];
const MAX_DOC = 1500000;            // Zeichen je Dokument (D1 erlaubt etwa 2 MB je Zeile)
const SESSION_DAYS = 365;
const MAX_FAILS = 10, LOCK_MIN = 15; // nach 10 falschen Versuchen 15 Minuten gesperrt

const enc = new TextEncoder();
const hex = buf => [...new Uint8Array(buf)].map(b => b.toString(16).padStart(2, '0')).join('');
const sha256 = async s => hex(await crypto.subtle.digest('SHA-256', enc.encode(s)));
const rand = n => hex(crypto.getRandomValues(new Uint8Array(n)));
const now = () => Date.now();

function eq(a, b) { // Vergleich in konstanter Zeit
  if (a.length !== b.length) return false;
  let d = 0; for (let i = 0; i < a.length; i++) d |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return d === 0;
}

let ready = false;
async function setup(db) {
  if (ready) return;
  await db.batch([
    db.prepare('CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE NOT NULL, salt TEXT NOT NULL, hash TEXT NOT NULL, created INTEGER NOT NULL, fails INTEGER NOT NULL DEFAULT 0, lock_until INTEGER NOT NULL DEFAULT 0)'),
    db.prepare('CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires INTEGER NOT NULL)'),
    db.prepare('CREATE TABLE IF NOT EXISTS docs (user_id INTEGER NOT NULL, app TEXT NOT NULL, ver INTEGER NOT NULL, doc TEXT NOT NULL, updated INTEGER NOT NULL, PRIMARY KEY (user_id, app))'),
    db.prepare('CREATE INDEX IF NOT EXISTS sessions_user ON sessions (user_id)'),
  ]);
  ready = true;
}

function cors(req) {
  const o = req.headers.get('Origin') || '';
  return {
    'Access-Control-Allow-Origin': ORIGINS.includes(o) ? o : ORIGINS[0],
    'Access-Control-Allow-Methods': 'GET, POST, PUT, DELETE, OPTIONS',
    'Access-Control-Allow-Headers': 'Content-Type, Authorization',
    'Access-Control-Max-Age': '86400',
    'Vary': 'Origin',
  };
}
const json = (req, status, body) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json', ...cors(req) } });
const err = (req, status, code, msg) => json(req, status, { error: code, message: msg });

const okUser = u => typeof u === 'string' && /^[a-z0-9._-]{3,40}$/.test(u);
const okKey = k => typeof k === 'string' && /^[A-Za-z0-9+/=]{40,100}$/.test(k);
const okApp = a => /^[a-z0-9_-]{1,40}$/.test(a);

async function body(req) { try { return await req.json(); } catch (e) { return null; } }

async function newSession(db, uid) {
  const token = rand(32);
  await db.prepare('INSERT INTO sessions (token, user_id, expires) VALUES (?, ?, ?)')
    .bind(await sha256(token), uid, now() + SESSION_DAYS * 864e5).run();
  return token;
}

async function auth(req, db) {
  const m = /^Bearer ([0-9a-f]{64})$/.exec(req.headers.get('Authorization') || '');
  if (!m) return null;
  const th = await sha256(m[1]);
  const s = await db.prepare('SELECT user_id, expires FROM sessions WHERE token = ?').bind(th).first();
  if (!s || s.expires < now()) return null;
  return { uid: s.user_id, th };
}

export default {
  async fetch(req, env) {
    if (req.method === 'OPTIONS') return new Response(null, { status: 204, headers: cors(req) });
    const db = env.DB;
    if (!db) return err(req, 500, 'no_db', 'D1-Datenbank ist nicht als "DB" verbunden.');
    const url = new URL(req.url), p = url.pathname.replace(/\/+$/, '') || '/';
    try {
      await setup(db);
      if (p === '/health' || p === '/') return json(req, 200, { ok: true });

      if ((p === '/signup' || p === '/login') && req.method === 'POST') {
        const b = await body(req);
        const user = b && String(b.user || '').toLowerCase();
        if (!okUser(user)) return err(req, 400, 'bad_user', 'Benutzername: 3 bis 40 Zeichen, nur a-z, 0-9, Punkt, Strich, Unterstrich.');
        if (!okKey(b.key)) return err(req, 400, 'bad_key', 'Ungültige Anmeldedaten.');
        if (p === '/signup') {
          const salt = rand(16);
          try {
            await db.prepare('INSERT INTO users (name, salt, hash, created) VALUES (?, ?, ?, ?)')
              .bind(user, salt, await sha256(salt + b.key), now()).run();
          } catch (e) { return err(req, 409, 'taken', 'Dieser Benutzername ist schon vergeben.'); }
          const u = await db.prepare('SELECT id FROM users WHERE name = ?').bind(user).first();
          return json(req, 200, { token: await newSession(db, u.id), user });
        }
        const u = await db.prepare('SELECT id, salt, hash, fails, lock_until FROM users WHERE name = ?').bind(user).first();
        if (!u) return err(req, 401, 'wrong', 'Benutzername oder Passwort stimmt nicht.');
        if (u.lock_until > now()) return err(req, 429, 'locked', 'Zu viele Versuche. Bitte in ' + Math.ceil((u.lock_until - now()) / 60000) + ' Minuten noch einmal.');
        if (!eq(await sha256(u.salt + b.key), u.hash)) {
          const f = u.fails + 1;
          await db.prepare('UPDATE users SET fails = ?, lock_until = ? WHERE id = ?')
            .bind(f >= MAX_FAILS ? 0 : f, f >= MAX_FAILS ? now() + LOCK_MIN * 60000 : 0, u.id).run();
          return err(req, 401, 'wrong', 'Benutzername oder Passwort stimmt nicht.');
        }
        if (u.fails) await db.prepare('UPDATE users SET fails = 0 WHERE id = ?').bind(u.id).run();
        await db.prepare('DELETE FROM sessions WHERE user_id = ? AND expires < ?').bind(u.id, now()).run();
        return json(req, 200, { token: await newSession(db, u.id), user });
      }

      const a = await auth(req, db);
      if (!a) return err(req, 401, 'auth', 'Bitte neu anmelden.');

      if (p === '/logout' && req.method === 'POST') {
        await db.prepare('DELETE FROM sessions WHERE token = ?').bind(a.th).run();
        return json(req, 200, { ok: true });
      }
      if (p === '/account' && req.method === 'DELETE') {
        await db.batch([
          db.prepare('DELETE FROM docs WHERE user_id = ?').bind(a.uid),
          db.prepare('DELETE FROM sessions WHERE user_id = ?').bind(a.uid),
          db.prepare('DELETE FROM users WHERE id = ?').bind(a.uid),
        ]);
        return json(req, 200, { ok: true });
      }

      const m = /^\/data\/([^/]+)$/.exec(p);
      if (m && okApp(m[1])) {
        const app = m[1];
        const cur = await db.prepare('SELECT ver, doc, updated FROM docs WHERE user_id = ? AND app = ?').bind(a.uid, app).first();
        if (req.method === 'GET') return json(req, 200, cur ? { ver: cur.ver, doc: JSON.parse(cur.doc), updated: cur.updated } : { ver: 0, doc: null, updated: 0 });
        if (req.method === 'PUT') {
          const b = await body(req);
          if (!b || typeof b.ifVer !== 'number' || b.doc === undefined) return err(req, 400, 'bad_body', 'ifVer und doc fehlen.');
          const text = JSON.stringify(b.doc);
          if (text.length > MAX_DOC) return err(req, 413, 'too_big', 'Die Daten sind zu groß.');
          const ver = cur ? cur.ver : 0;
          if (b.ifVer !== ver) return json(req, 409, { error: 'conflict', ver, doc: cur ? JSON.parse(cur.doc) : null });
          const r = cur
            ? await db.prepare('UPDATE docs SET ver = ?, doc = ?, updated = ? WHERE user_id = ? AND app = ? AND ver = ?').bind(ver + 1, text, now(), a.uid, app, ver).run()
            : await db.prepare('INSERT OR IGNORE INTO docs (user_id, app, ver, doc, updated) VALUES (?, ?, 1, ?, ?)').bind(a.uid, app, text, now()).run();
          if (!r.meta || !r.meta.changes) {
            const c2 = await db.prepare('SELECT ver, doc FROM docs WHERE user_id = ? AND app = ?').bind(a.uid, app).first();
            return json(req, 409, { error: 'conflict', ver: c2 ? c2.ver : 0, doc: c2 ? JSON.parse(c2.doc) : null });
          }
          return json(req, 200, { ver: ver + 1 });
        }
      }
      return err(req, 404, 'not_found', 'Unbekannte Adresse.');
    } catch (e) {
      return err(req, 500, 'server', 'Serverfehler: ' + String(e && e.message || e).slice(0, 200));
    }
  },
};
