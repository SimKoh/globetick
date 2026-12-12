# Sync-Server (Cloudflare Worker + D1)

Login und Datenspeicher für Globetick und weitere eigene Apps.

- Code: `worker.js`, Einstellungen: `wrangler.jsonc`
- Cloudflare baut den Worker bei jedem Push auf `main` aus diesem Ordner (Root directory: `server`).
- D1-Datenbank `globetick` ist als `DB` verbunden; die Tabellen legt der Worker selbst an.
- Test: `https://globetick-api.kohlruss-simon.workers.dev/health` liefert `{"ok":true}`.
- Weitere Apps: Webadresse in `ORIGINS` in `worker.js` eintragen; jede App speichert unter `/data/<appname>`.
