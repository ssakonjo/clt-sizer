# clt-sizer

Automates the point-supported CLT floor panel study: baseplate and ply sizing,
RFEM 6 modelling and analysis, and the moment and deflection checks. A batch
used to take half a day of spreadsheet, macro and RFEM work. With this tool it
runs in minutes.

## What the current process does

The team is building a **design table** of point-supported CLT panels: for
each bay size, load and fire rating, it finds the smallest ply count and
square column baseplate that work, then confirms bending and deflection with
an RFEM plate model.

```mermaid
flowchart LR
    A["Feuil1<br/>bays, loads, fire"] --> B["Cleaned<br/>one row per case<br/>(ID 1.1, 1.2 ...)"]
    B -->|"VBA CheckBaseplates"| C["TIM CSA O86 workbook<br/>'Full panel- double span'<br/>punching shear"]
    C -->|"plies, baseplate,<br/>Vp utils, Mr"| B
    B -->|"rfem_library.py<br/>(per row)"| D["RFEM 6 template model<br/>ambient + fire panel"]
    D -->|"CO1-CO4 results"| B
    B --> E["Utilisations and<br/>L/240, L/180 checks"]
```

1. **Case matrix** (`Point support - Macro.xlsm`, sheet `Cleaned`): one row per
   bay (short x long), SDL, live load and minutes of char. Kd comes from the
   SDL/live ratio.
2. **Baseplate sizing** (VBA macro `CheckBaseplates`): for each row it tries
   3, 5, 7 and 9 plies (35 mm layers), and for each ply count baseplates from
   200 to 400 mm in 50 mm steps. Each trial goes into the CSA O86 workbook
   (sheet `Full panel- double span`): spans, 1.25D + 1.5L, fire load D + L,
   FRR and Kd. The first trial where punching shear (`F49`) and fire punching
   shear (`F51`) are both ≤ 1 is kept, with the moment resistances `Mr`.
3. **RFEM model** (`rfem_library.py`, Dlubal gRPC API): a double-span panel,
   2 x long by short, on six columns (corners and mid-length of each long
   edge). Each baseplate is its own supported surface: a quarter plate at the
   corners and a half plate at the mid-edges. A second copy with the charred
   (residual) thickness sits beside it as the fire panel. SDL goes in LC2 and
   live load in LC3, on top of a template model that already has the CLT
   thicknesses, supports and combinations CO1-CO4.
4. **Results**: governing `m_x`, `m_y` (CO1 ambient, CO2 fire) and `u_z` (CO3
   long-term, CO4 creep) go back into `Cleaned` columns V:AA. The sheet then
   works out the utilisations and span/deflection ratios on the bay diagonal.

## What this tool does

`clt-sizer` runs steps 2 to 4 as one batch, from a command line or a browser
app:

| Step | How | Needs |
|---|---|---|
| Load cases | the `Cleaned` sheet, a CSV, or a generated matrix | nothing |
| Size baseplates | built-in CSA O86 punching-shear calculation, same search as the macro (or, optionally, the TIM workbook driven in Excel) | nothing |
| Preview geometry | plots the RFEM panels before anything goes to RFEM | nothing |
| Model + solve | opens the template, creates all objects in one request, calculates and reads CO1-CO4 | RFEM 6 + Dlubal API key |
| Check | moment utilisations, L/240 long-term, L/180 creep, Vp | nothing |
| Report | `clt_results.xlsx` with PASS/FAIL, and optional write-back into `Cleaned` | Excel for write-back |

Built for unattended batches:

* **Template never modified.** Each case opens a fresh copy of the template.
  The solved model can be saved as `case_<id>.rf6` for review.
* **Errors checked before RFEM.** Bad geometry and missing template
  thicknesses (for example a 3-ply panel, or 5-ply at 120 min) are caught
  before any billable API request. About 9 API calls are made per case.
* **One bad case does not stop the batch.** It is reported and the rest
  carry on.
* **Write-back matches rows by case ID**, not by row position.

### Panel layouts

Each case has a `layout` and, for double spans, an optional second bay:

| Layout | Columns | Bays | Deflection check |
|---|---|---|---|
| `double` (default) | 6: corners and the middle of each long edge | `long_m` and `long_m` | one value; bay diagonal |
| `double` with `span2_m` | 6, middle columns at x = `long_m` | `long_m` and `span2_m` | each bay on its own diagonal; the worse bay governs |
| `single` | 4 corners | one `short_m` x `long_m` bay | panel diagonal |

When the bays differ, the main panel surface is split along the middle
column line into one surface per bay, so RFEM reports each bay's deflection
on its own (results workbook columns "Bay 2 ... defl"). Equal bays keep the
original model unchanged. Cases read from `Cleaned` are equal double spans.

Sizing follows the layout: single spans use the single-span sheet's
calculation, double spans the double-span one with `l2 = span2_m`. The
optional Excel backend only drives the double-span sheet.

### Sizing without Excel

`o86.py` is our own Python implementation of the punching-shear and moment
resistance calculation in the TIM workbook (`Full panel- single span` and
`Full panel- double span`). It replaces Excel by default
(`sizing.backend = "builtin"`). It was checked against the workbook
recalculated in LibreOffice:

* about 1,100 random inputs across both sheets (spans 2.5-6 m with unequal
  bays, loads 1-6 kPa, 3-9 plies, baseplates 200-400 mm, fire 0/40/60/120,
  other lamination grades): every output matches to about 1e-15;
* all 208 cases of `Cleaned`: the same plies, baseplate, utilisations and
  four Mr values as the macro stored.

To match the workbook exactly, a few of its quirks are copied on purpose
(marked "Workbook convention" in `o86.py`). See points 8 to 11 below.

### Grades (E1, V2, ...)

Each case has a grade (`rating`, column Q of `Cleaned`). Sizing uses that
grade's layup; a blank grade uses `sizing.rating` (E1).

| Grade | 0 deg laminations | 90 deg laminations | Note |
|---|---|---|---|
| E1 | 1950 Fb-1.7E SPF MSR | No. 3/Stud SPF | the double-span sheet's layup |
| E2 | 1650 Fb-1.5E D.Fir-L MSR | No. 3/Stud D.Fir-L | |
| E3 | 1200 Fb-1.2E Northern MSR | No.3/Stud Northern | |
| V1 | No. 1/No. 2 D.Fir-L | No. 3/Stud D.Fir-L | |
| V2 | No. 1/No. 2 SPF | No. 3/Stud SPF | the single-span sheet's layup |

The engineers should confirm these layups. Others can be added under
`[sizing.ratings]` in `config.toml`, using the grade names from the
workbook's MatlTables.

**Re-running with another grade:**

* in the app, select cases and click "Set grade ...", or edit the Grade
  column, then run again;
* changing a case's grade, spans, loads, layout or fire clears that case's
  old results, so only the changed cases are re-run;
* to compare grades side by side, generate the matrix with several grades
  (app "Grades", or `clt-sizer generate ... --grade E1 V2`).

**RFEM needs matching thicknesses.** The template's multilayer thicknesses
carry the lamination material, so a V2 panel modelled with the E1
thicknesses would have the wrong stiffness. Add the other grade's
thicknesses to the template and list their numbers under
`[template.grades.V2]` in `config.toml` (example in the file). Until then,
cases with that grade can be sized but are refused before RFEM, with a
message saying so.
`sizing.backend = "excel"` still drives the workbook through Excel for a
cross-check.

### Verified

* The sizing port (`sizing.py`) was run against the real
  `TIM_CAN_SI_CLTPanelDesign_CSAO86-24_v2.0.xlsx` (recalculated with
  LibreOffice). It reproduces exactly the plies, baseplate, Vp utilisations
  and Mr values the VBA macro wrote into `Cleaned`.
* The RFEM objects are built with the real `dlubal.api` 2.16 SDK in the tests.
  Every surface boundary is a closed loop, and the surface areas add up to
  the panel area.
* Not tested here: running against a live RFEM (no licence in CI). The
  RFEM calls are the same ones `rfem_library.py` already used. Run one case
  first (see below).

## Setup (each engineer's Windows laptop, with RFEM 6)

Each engineer runs the app on their own laptop, next to their own RFEM. The
app opens in the browser but only on that laptop; nothing is shared over the
network.

1. Install Python 3.12 from python.org (tick "Add python.exe to PATH").
2. Get this folder onto the laptop (GitHub "Download ZIP" and unzip, or
   `git clone`), e.g. to `C:\CLT\clt-sizer`.
3. Double-click `windows\Install CLT Sizer.bat`. When asked, type the RFEM
   version from RFEM's Help > Info (e.g. `6.13`), so the matching Dlubal API
   package is installed.
4. Edit `config.toml` in that folder: set the RFEM template path (and the
   template's object numbers if they differ: thicknesses, support, LC/CO).
5. Save your own Dlubal API key (below), open RFEM, and double-click
   `windows\Check CLT Sizer.bat`. Everything should say OK.
6. From then on: open RFEM, double-click `windows\Start CLT Sizer.bat`.

The same by hand:

```bat
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -e ".[all]" "dlubal.api~=2.13.0"
clt-sizer init-config
```

The CSA O86 workbook path is only needed with `sizing.backend = "excel"`.

### Taking turns with the CLT licence

Sizing needs no licence: anyone can size, preview and download results at
any time. Only the RFEM step needs the CLT licence (the Multilayer Surfaces
add-on) on your PC for the whole run, at roughly 2 minutes per case.

* **Before a run**, make sure the licence is on your PC (RFEM, Options >
  Licence). The app shows how long the selected cases will take.
* **If the licence is not there**, RFEM runs in demo mode and gives no
  results. The app stops after two such cases, says so, and does not waste
  more time or API requests.
* **Progress is saved after every case** (`clt_runs/latest_cases.csv` in the
  app, `<output>_cases.csv` on the command line). If you need to hand the
  licence over, close the app; the cases finished so far are kept.
* **To carry on later**, click "Carry on from saved progress" (or
  `clt-sizer run clt_results_cases.csv --skip-done`). Cases that already
  have results are skipped.
* Run long batches when nobody else needs the licence, e.g. overnight.

### API key

RFEM is driven through the Dlubal API, which needs an **API Service**
subscription on top of the RFEM licence. Get the key (it starts with `AK`)
from the Dlubal Extranet, under *My Data*. Save it in
`%LOCALAPPDATA%\Dlubal\api\config.ini`, which is the file the existing
scripts use:

```ini
[api_keys]
default = AK-your-key-here
```

**Match `dlubal.api` to your RFEM version.** RFEM prints a "Version mismatch"
warning when they differ, naming the right version. For RFEM 6.13 that is
`pip install dlubal.api==2.13.9`. Versions before 2.16 keep the key file
inside the package (`.venv\Lib\site-packages\dlubal\api\config.ini`), not in
`%LOCALAPPDATA%`. `clt-sizer check` shows which file is used.

To keep several keys, add one line per key (`team = AK-...`) and set
`api_key_name = "team"` in `config.toml`.

### First run

1. Open RFEM 6 and leave it running. No model needs to be open.
2. Check the setup:

   ```bat
   clt-sizer check "Point support - Macro.xlsm" -c config.toml
   ```

   It confirms the settings file, the template, the case list, the API key
   and the RFEM connection. It also shows how many API requests your plan
   has left. Fix anything marked `!!`.
3. Run one case and compare it with the existing RFEM result in `Cleaned`
   row 4. Run it on a copy of the workbook:

   ```bat
   clt-sizer run "Point support - Macro copy.xlsm" -c config.toml --ids 1.1 -o test_1.1.xlsx
   ```

   It should give Mx,f −35.1166, My,f 13.8424, long-term 4.4939 mm and creep
   5.5001 mm. If the numbers are far off, try
   `geometry.double_span_direction = "short"`.

## Use

**Browser app** (recommended):

```bat
clt-sizer ui
```

1. Load the `Cleaned` sheet, or generate a matrix.
2. Edit the cases if needed.
3. Preview the geometry.
4. Run **Size**, **RFEM** or **Both**.
5. Download the results, or write them back into the workbook.

**Command line:**

```bat
:: start small: one case, check it in RFEM, then run everything
clt-sizer run "Point support - Macro.xlsm" -c config.toml --ids 1.1

:: full batch: size, then model and solve in RFEM, then write back
clt-sizer run "Point support - Macro.xlsm" -c config.toml --size --write-back

:: build a new case matrix
clt-sizer generate --span 3x4.5 3.5x4.5 3x3 --sdl 2.5 2.75 --live 1.9 4.8 --fire 120 60 40 0 -o cases.csv

:: middle columns off centre (4.5 m + 3.5 m bays), and single spans
clt-sizer generate --span 3x4.5+3.5 3x4.5 --layout double single --sdl 2.5 --live 1.9 -o cases.csv

:: geometry pictures only (no RFEM, no Excel)
clt-sizer preview cases.csv --numbers
```

## Points for the team to confirm

These came up while reading the workbooks and script. The tool takes a
position on each one, and each can be changed in config or code.

1. **Sign of moments (fixed here).** `rfem_library.extract_panel_results`
   stores the *signed* value as `abs_max` for moments, and `Cleaned` divides it
   by Mr. A governing hogging moment then gives a negative utilisation
   (row 4: Mx util = −0.24), so a failing panel can look as if it passes. The
   tool uses |M_f| / M_r. The report still shows the signed values.
2. **Creep check formula (fixed here).** `Cleaned!AC` is
   `SQRT(C^2+D^2)*1000/AA`, which uses the SDL column (D) where the short span
   (B) belongs. The tool uses the bay diagonal, as column AB does.
3. **Panel orientation (assumed).** The panel is modelled as 2 x long by
   short, with the double span in the long direction. This matches the sizing
   workbook (`l1 = l2 = long`, `w = short`) and the baseplate is half its side
   (`A = BP/2`). If the RFEM driver used the other orientation, set
   `geometry.double_span_direction = "short"`.
4. **3-ply panels.** The macro can choose 3-ply, but the RFEM template has no
   3-ply thickness (`NORMAL_THICKNESS = {5, 7, 9}`). There is also no 5-ply
   thickness at 120 min. Those cases are flagged before RFEM. Add the
   thicknesses to the template and config, or remove 3 from `sizing.plies`.
5. **Self-weight in the punching shear load.** The macro writes
   `1.25·SDL + 1.5·L` into the workbook, with no CLT self-weight, and Kd uses
   SDL/L. If SDL does not already include the panel weight, the factored load
   is low by about 1.25 x 0.5-1.1 kPa. The factors are in `[sizing]`. A
   self-weight term would be a small change if wanted.
6. **Stale values on FAIL.** When no size passes, the macro writes `FAIL` but
   leaves the old Mr values in R:U. The tool clears them.
7. `Cleaned!K` is headed "Thickness (mm)" but holds the ply count, and `P`
   holds a span/deflection ratio, not millimetres.
8. **Single-span sheet, fire section (fixed).** Cell `C20` of
   `Full panel- single span` had no residual-thickness formula, so with 6 or
   more plies layer 6 was left out of the fire section (conservative: up to
   about half the fire weak-axis Mr). The team confirmed it should read
   `=IF(B20="","",IF(B20-F20<=4,"",B20-F20))` like the cells around it. The
   tool uses the corrected calculation; it matches the workbook with that
   formula filled in on 150 of 150 random single-span inputs. Set
   `sizing.single_span_layer6_fire_gap = true` to reproduce the old sheet.
9. **3-ply panels never pass a fire rating.** With two or fewer residual
   layers the workbook's weak-axis fire calculation errors, so the fire
   utilisation is treated as failing. This is why the macro never picks
   3-ply with fire.
10. **Kfi.** The workbook finds MSR grades with an approximate `MATCH` on
    unsorted text. It works for the E1 layup but can miss MSR in mixed layups.
    The tool uses Kfi = 1.25 if any layer is an MSR grade, else 1.5.
11. **Other copy-paste references in the workbook** (reproduced, listed in
    `o86.py`). Examples:
    * some punching columns test a neighbouring column's support condition;
    * the weak-axis rolling shear uses another layer's strength;
    * the double sheet counts the edge columns' widths twice in the support
      perimeter;
    * the ambient minimum leaves out columns 5-6.

    Worth a review with the workbook's author.

## Layout

```
src/clt_sizer/
  cases.py      case model, Cleaned-sheet reader, matrix generator
  o86.py        CSA O86 punching shear + Mr (built-in sizing)
  o86_materials.py  lamination grades (MatlTables)
  sizing.py     optional: drive the TIM workbook in Excel (xlwings)
  geometry.py   panel/baseplate geometry (from rfem_library.py R7)
  rfem_model.py RFEM objects, solve, read CO1-CO4
  results.py    governing values and design checks
  pipeline.py   batch runner
  excel_io.py   results workbook, write-back to Cleaned
  preview.py    geometry plot
  cli.py, app.py
tests/          pytest, no RFEM, Excel or workbook needed
```

Run the tests with `pip install -e ".[dev]"` and then `pytest`.
