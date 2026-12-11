"""Startet einen Datenlauf auf dem Zweig data-topsights.

Der Ablauf .github/workflows/topsights.yml führt diese Datei aus, sobald sie sich ändert.
JOB wählt, was berechnet wird; RUN wird hochgezählt, um einen weiteren Durchlauf anzustoßen.
  'sights': Sehenswürdigkeiten (tools/sights_build.py -> topsights.json, sights.txt)
  'parks':  Nationalparks mit Grenzen (tools/parks.py -> parks.json, parks.txt)
"""
JOB = 'parks'
RUN = 10
import runpy

runpy.run_path('tools/sights_build.py' if JOB == 'sights' else 'tools/parks.py', run_name='__main__')
