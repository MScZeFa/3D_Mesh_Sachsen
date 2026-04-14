# 3D_Mesh_Sachsen

Werkzeug- und Konfigurationssammlung zur Bereitstellung eines saechsischen 3D-Meshes als statischer I3S-/SceneServer-Dienst auf Basis mehrerer SLPK-Dateien.

Der Repository-Inhalt umfasst:

- die aktuelle Build-, Merge- und Testlogik unter `mesh-web/`
- die Projektgrenzen unter `shp/`
- einen leeren Eingangspfad fuer SLPKs unter `slpk/`
- die urspruenglichen Referenzskripte unter `ursprung_skripte/`
- die technische Dokumentation unter `documentation.md`
- die Betriebs- und Architektur-Dokumentation unter `Sachsen_3D_Mesh_Aktueller_Stand_und_Betrieb.md`

Nicht enthalten sind:

- grosse Rohdaten bzw. SLPK-Inhalte
- generierte Build-Ausgaben unter `mesh-output/`
- lokale Logs und Python-Cache-Dateien

## Voraussetzungen

- Windows mit PowerShell
- Python 3
- GDAL / OGR Python-Bindings (`osgeo`)

## Einstieg

Jobs auflisten:

```powershell
powershell -ExecutionPolicy Bypass -File .\mesh-web\run\run_mesh_build.ps1 -ListJobs
```

Build starten:

```powershell
powershell -ExecutionPolicy Bypass -File .\mesh-web\run\run_mesh_build.ps1
```

Lokalen Dev-Server starten:

```powershell
powershell -ExecutionPolicy Bypass -File .\mesh-web\run\run_i3s_dev_server.ps1 `
  -Port 8000 `
  -Service bf25-los1-leipzig
```

Viewer:

```text
http://127.0.0.1:8000/viewer/index.html
```

## SLPK-Ablage

Die fuer den Build benoetigten `*.slpk`-Dateien werden lokal in den Ordner `slpk/` gelegt. Dieser Repository-Stand enthaelt absichtlich nur einen leeren Platzhalterordner.
