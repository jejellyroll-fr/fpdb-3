# Validating the SQLite protections on the Windows package (#969)

A manual run to do on the packaged `fpdb.exe` before releasing the protections:
import stops on a damaged database, a healthy backup is restored, import resumes.

It uses a throwaway data folder, so your real database is never opened. Close any
other fpdb and HUD first. You need Python on the machine for step 3 only.

The diagnostic command used in steps 3 and 6 ships in the package:

```powershell
function Test-Db { (Start-Process .\fpdb.exe -ArgumentList '--run-module','fpdb_3_legacy.db_health','diagnose',"`"$db`"",'--json',"`"$data\report.json`"" -Wait -PassThru).ExitCode }
```

Run it after setting `$data` and `$db` (step 0). It returns 0 for a healthy database
and 2 for a damaged one.

## 0. Get the package

Build it from `development` (Actions > CI > Run workflow, or the command below) and
unzip the `fpdb-pyinstaller-windows-x64` artifact.

```powershell
gh workflow run ci.yml --ref development
```

In PowerShell, from the unzipped folder that holds `fpdb.exe`:

```powershell
$data = "$env:TEMP\fpdb-validation"
$db = "$data\database\fpdb.db3"
.\fpdb.exe --data-dir $data
```

Prepare two PokerStars hand-history files with different hands, `A.txt` and
`B.txt`, in a folder of their own.

## 1. A healthy import

1. Import `A.txt` with Bulk Import. Note the number of hands stored: **N_A**.

## 2. A healthy backup

1. **Database > Back Up Database Now**.
2. Close fpdb.
3. Check that `$data\database\backups` holds a `.db` file and its `.json`.

```powershell
$backup = (Get-ChildItem "$data\database\backups\*.db" | Sort-Object LastWriteTime | Select-Object -Last 1).FullName
```

## 3. Damage the database

With fpdb and the HUD closed, overwrite the first page of the `Hands` table:

```powershell
@'
import sqlite3, sys
path = sys.argv[1]
con = sqlite3.connect(path)
con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
size = con.execute("PRAGMA page_size").fetchone()[0]
root = con.execute("SELECT rootpage FROM sqlite_master WHERE name = 'Hands'").fetchone()[0]
con.close()
with open(path, "r+b") as handle:
    handle.seek((root - 1) * size)
    handle.write(b"\xff" * size)
print("damaged page", root)
'@ | python - $db
```

`Test-Db` must now return **2**.

## 4. The import stops

1. Start `.\fpdb.exe --data-dir $data` and import `B.txt`.

| Check | Expected |
| --- | --- |
| Import window | "Database damaged: imports stopped, no hand history was moved." |
| `B.txt` | still in its folder, not moved to a failed folder |
| `$data\database` | a new `fpdb.db3.fault-<timestamp>` folder holding the database files |
| Application | still responds, closes normally |

2. Start auto-import on the folder of `B.txt`, then, while it runs, copy a third
   hand-history file into that folder: it must store nothing and move nothing.
3. Close fpdb and check in Task Manager that no `fpdb.exe` is left.

## 5. Restore the backup

The package has no restore menu; the command runs through the executable. It is a
windowed program, so it prints nothing: read the exit code.

```powershell
$p = Start-Process .\fpdb.exe -ArgumentList '--run-module','fpdb_3_legacy.db_backup','restore',"`"$backup`"","`"$db`"",'--yes' -Wait -PassThru
$p.ExitCode
```

| Check | Expected |
| --- | --- |
| Exit code | 0 (1 means refused: usually fpdb or the HUD is still running) |
| `$data\database` | a new `fpdb.db3.replaced-<timestamp>` folder holding the damaged files |

## 6. The import resumes

1. Start `.\fpdb.exe --data-dir $data` and import `B.txt`. All its hands are stored:
   total **N_A + N_B**. Without `--data-dir`, fpdb opens your real database.
2. Import `A.txt` again: every hand is reported as a duplicate, the total does not change.
3. Close fpdb. `Test-Db` must return **0**.

## What has been checked so far

The sequence of steps 1 to 6 was run from source on macOS (December 2026): the
import halted with a storage fault, `B.txt` stayed in place, the fault folder was
created, the restore returned 0, the import resumed from 2 to 4 hands, a second
import of `A.txt` found 2 duplicates and `integrity_check` returned `ok`.

Not checked: anything specific to the Windows package, including the messages in
the interface, auto-import, file locking on Windows, and the `--run-module`
commands.

## When done

```powershell
Remove-Item -Recurse -Force $data
```
