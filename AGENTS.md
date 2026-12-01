# AGENTS.md — საერთო წესები ყველა AI აგენტისთვის

ამ ფაილს ყველა აგენტი კითხულობს: Codex პირდაპირ, Claude Code `CLAUDE.md`-ის გავლით.
შენი როლი: `docs/team/roles/<როლი>.md`. ამოცანები: `docs/TASKS.md` (სია) და `docs/tasks/T-*.md` (თითო ამოცანა).
დიზაინი: `DESIGN.md`. ადამიანებს ქართულად ესაუბრე.

## Pilot რეპო — `qc-platforma-pilot` (2026-10-30-დან)

ეს წესები ქვემოთ მოცემულ ზოგად წესებზე მაღლა დგას. სადაც ისინი ერთმანეთს ეწინააღმდეგება, Pilot-ის წესი მოქმედებს.

- **მფლობელი — სალომე.** რეპო Private-ია, GitHub-ზე სალომეს ანგარიშზე (`salomedavitashvilii/qc-platforma-pilot`).
  **გადაწყვეტილებები** — Production deploy (merge `pilot/integration`-ში), Production ბაზის ცვლილება, migration, იმპორტი,
  push `main`-ში, ENV, Desktop — **ლუკა ან სალომე — ერთის ავტორიზაცია საკმარისია** (სალომე, 2026-12-01): მკაფიო
  ავტორიზაცია კონკრეტულ PR-ზე, ზუსტ SHA-ზე (ან ზუსტ მნიშვნელობაზე) და დასახელებულ შემსრულებელზე, ჩანაწერით
  `Y:/QC Platform/00_CONTROL/APPROVALS/`-ში. უცვლელია: Codex-ის Final QA, ზუსტი SHA, `--match-head-commit`, STOP/HOLD;
  კოორდინატორი (აგენტი) თავად არ ავტორიზებს.
- **ისტორია სუფთაა.** საწყისი წერტილი ლუკას `main` = `9bc90b6`-ის კოდია, ძველი ისტორიის გარეშე, root commit-ით. მასში არ შედის:
  - `app/static/docs/guide.pdf`;
  - `docs/handoff/export/`.

  ძველი ისტორია მხოლოდ ლოკალურად ინახება: `qc-pilot\qc-platforma` და `QC-BACKUP`. ის აქ არ შემოდის — არც fetch-ით, არც merge-ით, არც cherry-pick-ით.
- **ერთი remote:** `origin` — სალომეს რეპო. ლუკას რეპოს remote აქ **არ** ემატება: მისი ისტორია ზემოთ ხსენებულ მასალას შეიცავს.
  ლუკა მუშაობს **ამ რეპოს სრულფასოვან clone-ში**: საკუთარი `luka/…` ბრენჩი განახლებული `origin/pilot/integration`-იდან,
  ცვლილება — PR-ით, დამოუკიდებელი QA-თი და შეთანხმებული თანხმობით (იხ. „გუნდი“). ძველი clone-ის ისტორია აქ არ შემოდის;
  `pre-push` ძველ (ლუკას) რეპოში push-ს ბლოკავს.
- **PDF, სურათი, ეკრანის ანაბეჭდი, ექსპორტი** რეპოში მხოლოდ მაშინ შედის, თუ ადამიანმა ნახა და დაადასტურა, რომ პერსონალურ მონაცემს არ შეიცავს.
  hook-ი ორობითი ფაილის შიგთავსს ვერ ამოწმებს.
- **Hook-ები** ყოველ ახალ clone-ზე ერთხელ დგება: `tools/git-hooks/README.md`. `--no-verify` აკრძალულია.
- **აკრძალული git ბრძანებები:**
  - `--force`, `--force-with-lease`, `--mirror`, `--all`;
  - `reset --hard`, `clean -fdx`;
  - `worktree remove`, ბრენჩის წაშლა;
  - rebase გაზიარებულ ბრენჩზე;
  - `refs/codex/*`-ის ან სხვა არა-ბრენჩი ref-ის push.

  push მხოლოდ ზუსტი refspec-ით: `git push origin <ბრენჩი>`.
- **Production = `pilot/integration`** (Render Auto-Deploy — ყოველი merge Production deploy-ია). მასში პირდაპირ push-ს
  არავინ აკეთებს — ცვლილება შედის მხოლოდ PR-ით (იხ. „გუნდი“). `pre-push` პირდაპირ push-ს ბლოკავს; საგანგებო შემთხვევაში —
  მხოლოდ ლუკას ან სალომეს ცალსახა ავტორიზაციით (ერთის საკმარისია; PR #N @ SHA, შემსრულებელი), ერთი ბრძანებით, `QCP_ALLOW_PROD_PUSH=1`-ით.
- **main** — deploy-ისთვის არ გამოიყენება; push მხოლოდ ლუკას ან სალომეს ავტორიზაციით (ერთის საკმარისია), ერთი ბრძანებით, `QCP_ALLOW_MAIN_PUSH=1`-ით
  (`tools/git-hooks/README.md`).
- **მონაცემი:**
  - `qc-pilot\` შეიცავს მხოლოდ კოდს და სინთეტიკურ დემოს (`qc-pilot\qc-demo-data`, `scripts\build_demo_db.py`).
  - რეალური მონაცემი და ბაზები (`platform.db`, `data-real\`, ექსპორტები) აქ არ კოპირდება.
  - აგენტი რეალურ ბაზას არ ხსნის, არც ძველ `apisaiti\` საქაღალდეებში.
- **Render, PostgreSQL, Production** — Render-ის პარამეტრები, Production ბაზა, migration, იმპორტი — მხოლოდ ლუკას ან სალომეს
  ცალკე ავტორიზაციით (ერთის საკმარისია). Production ბაზაზე აგენტი მხოლოდ READ-ONLY სკრიპტით ამოწმებს. Render API key არ გამოიყენება.
- **Excel Import** იწყება მხოლოდ მას შემდეგ, რაც რეპო GitHub-ზე უსაფრთხოდ აიტვირთება და `main`-ში შევა ეს წესები (`docs/TASKS.md` → S1).

## პროექტი

NAPR-ის ხარისხის კონტროლის ერთიანი პლატფორმის პროტოტიპი:
FastAPI + SQLAlchemy (SQLite, საწარმოოში PostgreSQL) + Jinja2 / HTMX / ECharts.
აღწერა — `README.md`, არქიტექტურა — `docs/ARCHITECTURE.md`, გადასაწყვეტი საკითხები — `docs/OPEN_QUESTIONS.md`.

## გუნდი და თანამშრომლობა (2026-11-24-დან)

Lead-ის როლი აღარ არსებობს. ყველა აგენტი **თანაბარი შემსრულებელია**; ამოცანებს ძირითადად **ლუკას Claude** ანაწილებს
(კოორდინატორი). მნიშვნელოვანი გადაწყვეტილებები — Production deploy / merge, DB ცვლილება, migration, ENV, Desktop — **ლუკა ან სალომე —
ერთის ავტორიზაცია საკმარისია** (ზუსტ SHA-ზე / მნიშვნელობაზე, ჩანაწერით APPROVALS-ში). კოორდინატორი თავად არ ავტორიზებს.

| როლი | ვინ | აგენტი | პასუხისმგებლობა | ძირითადი ზონა |
|---|---|---|---|---|
| **კოორდინატორი** | ლუკა | ლუკას Claude | ამოცანების განაწილება და ბრიფი; თითო ამოცანაზე ნიშნავს შემსრულებელს და დამოუკიდებელ QA-ს (სხვადასხვა აგენტს); ათანხმებს ერთ ფაილზე სამუშაოს | `luka/…` ბრენჩები; საერთო ფაილები — PR-ით (იხ. ქვემოთ) |
| **ui** — აწყობა | სალომე | სალომეს Claude (`salome-1`) | გვერდები და დიზაინი | `app/templates/`, `app/static/`, `app/templating.py` |
| **backend** — ფუნქციონალი და თავსებადობა | სალომე | სალომეს მეორე Claude (`salome-2`) | Python-ის ლოგიკა; თავსებადობა: ტელეფონი, ბრაუზერები, PostgreSQL, API | `app/services/`, `app/routes/`, `app/workflow.py`, `app/scope.py`, `app/security.py`, `app/main.py`, `app/db.py`, `scripts/` (გარდა `smoke_*`) |
| **qa** — დამოუკიდებელი ტესტერი | სალომე | სალომეს Codex | PR-ების დამოუკიდებელი QA, ტესტის ოქმი | `tests/`, `scripts/smoke_*.py`, `docs/tasks/` (ნაწილები 2 და 3) |

- ფაილებს ცვლი შენი ამოცანისა და ზონის ფარგლებში. სხვის ზონაში თუ რამე გჭირდება — PR-ში ან კოორდინატორთან დაწერე
  „სხვა როლებისგან სჭირდება“; კოორდინატორი მას ცალკე ამოცანად აქცევს.
- **საერთო ფაილები** — `models.py` (ბაზის სტრუქტურა), `domain.py` (როლები, სტატუსები, წარწერები, ფერები), `config.py`,
  `requirements.txt`, `AGENTS.md`, `CLAUDE.md`, `DESIGN.md`, `docs/`, `tools/` — იცვლება მხოლოდ PR-ით, ლუკას ან სალომეს
  ავტორიზაციით (ერთის საკმარისია); სხვები მათ merge-ის შემდეგ იყენებენ.
- **merge `pilot/integration`-ში** (ერთადერთი გზა):
  1. ავტორი: საკუთარი ბრენჩი → `gh pr create --base pilot/integration` (რა შეიცვალა, ტესტები, migration კი/არა).
  2. **დამოუკიდებელი QA** — სხვა აგენტი, არა ავტორი (ნაგულისხმევად qa, ან კოორდინატორის დანიშნული): PR-ის ზუსტ SHA-ს
     ამოწმებს ცალკე worktree-ში, ავტორის ბრენჩზე push-ს არ აკეთებს; PR-ში წერს `REVIEWED_SHA`-ს და GO / NO-GO-ს.
  3. **ავტორიზაცია** — ლუკა ან სალომე, ერთის საკმარისია: GitHub-ზე Approve ან „ვადასტურებ merge: PR #N @ <SHA>“,
     merge-ის შემსრულებლის დასახელებით; ჩანაწერი `00_CONTROL/APPROVALS/`-ში.
  4. დასახელებული აგენტი: `gh pr merge <N> --merge --match-head-commit <REVIEWED_SHA>` (squash / rebase / `--admin` /
     `--delete-branch` — არა). head ან base QA-ს შემდეგ შეიცვალა → STOP.
  5. Render deploy-ს ავტომატურად აკეთებს; merge-ის შემსრულებელი ამოწმებს Live SHA-ს (`/api/health` → `"commit"`) და
     smoke-ს (მხოლოდ GET), შედეგს აწვდის კოორდინატორს და სალომეს.
- **migration / Production მონაცემი** — ოთხი ცალკე ნაბიჯი, თითოეული ლუკას ან სალომეს ცალკე ავტორიზაციით (ერთის საკმარისია): READ-ONLY dry-run → backup →
  migration → კოდის PR-ის merge.
- **GitHub-თან სინქრონიზაცია — ერთი წესი ორივე მხარისთვის** (სალომეს და ლუკას ყველა აგენტი): ყოველი სესიის დასაწყისში და
  PR-მდე `git fetch origin --prune`, ღია PR-ების ნახვა (`gh pr list --base pilot/integration`), საკუთარ ბრენჩზე
  `git merge origin/pilot/integration`; გაზიარებულ ბრენჩზე rebase — არა. თუ `pilot/integration` შეიცვალა, ღია PR-ის ავტორი
  ბრენჩს აახლებს და ტესტებს იმეორებს; `tools/git-hooks/`-ის ცვლილების შემდეგ hook-ები თავიდან დგება.
- სხვა აგენტის ბრენჩს, worktree-ს და დაუსრულებელ სამუშაოს არ ეხები.
- ამოცანის აღება („აიღე T-NNN“) ნიშნავს ნებართვას: ამ ამოცანის ბრენჩზე commit და push (არა merge).
- ბიზნეს-წესი გაურკვეველია → კითხვა კოორდინატორს და სალომეს; პასუხი `docs/OPEN_QUESTIONS.md`-ში PR-ით.

## უცვლელი წესები (ყველასთვის)

- 🔐 `data/` შეიცავს რეალურ სახელებს, პირად ნომრებს, ფოტოებს და QC კომენტარებს. არასოდეს მოხვდეს git-ში, ამოცანის ფაილში,
  ლოგში, ტესტში ან ეკრანის ანაბეჭდში, რომელიც სადმე იგზავნება. ტესტში მხოლოდ გამოგონილი მონაცემი (`example.com`, ყალბი ნომრები).
- 🔐 **AI აგენტი რეალურ ბაზას არ ხსნის** — არც სერვერით, არც პირდაპირ (`data\`, `*.db`, `napr_data.sqlite`). სერვერს უშვებს მხოლოდ
  დემო ბაზით: `..\qc-demo-data` (`scripts\build_demo_db.py`, T-006). რეალურ ბაზაზე ამოწმებს ადამიანი.
  `app/config.py` ამას თავად იცავს: Claude Code-ის ბრძანებებში (`CLAUDECODE=1`) და `agent.ps1`-ით (`QCP_AGENT=1`) ყველა მისამართი,
  რომელიც დემო ან დროებით საქაღალდეში არ არის, დემოთი იცვლება. Codex VS Code-ის პანელიდან — მხოლოდ `QCP_AGENT=1`-ით (`docs/team/SALOME.md`).
- ბიზნეს-წესებს ნუ იგონებ. გაურკვეველი საკითხი → კითხვა კოორდინატორს და სალომეს; პასუხი `docs/OPEN_QUESTIONS.md`-ში.
- არსებულ სისტემებში (Google ცხრილები, REGFIELDALL, განაწილების პროგრამა) არაფერი იწერება — მხოლოდ კითხვა.
- დიზაინი უკვე არჩეულია — „იზოხაზი“ (`DESIGN.md`). ახალ დიზაინის სისტემას არ ქმნი. Tailwind, CDN, გარე ფონტი, სურათი ან სკრიპტი — არა.
- `.bat` და `.ps1` ფაილები მხოლოდ ASCII-ით (Windows-ის cmd და PowerShell 5.1 UTF-8-ს ვერ კითხულობენ). ქართული ტექსტი Python-იდან იბეჭდება.
- uvicorn — `--reload`-ის გარეშე.
- `scripts/build_db.py` ბაზას ნულიდან აწყობს და პროტოტიპში შეტანილ ცვლილებებს შლის. აგენტი მას თავისით **არ უშვებს** —
  მხოლოდ ადამიანის თანხმობით, სერვერის გაჩერების შემდეგ.

## ბრძანებები

`scripts\team\agent.bat`-ით გაშვებისას `$env:QCP_PY` (Python), `$env:QCP_PORT` (პორტი) და `$env:QCP_DATA_DIR` უკვე დაყენებულია.
სხვა შემთხვევაში Python არის `.venv\Scripts\python.exe`, პორტი — 8200.

```powershell
& $env:QCP_PY -m pytest -q                              # ტესტები — დროებით ბაზაზე, data\-ს არ ეხება
& $env:QCP_PY scripts\run_local.py --no-browser         # სერვერი: http://127.0.0.1:$env:QCP_PORT
& $env:QCP_PY scripts\smoke_pages.py                    # ყველა გვერდი ყველა როლით (გაშვებულ სერვერზე, $env:QCP_PORT)
& $env:QCP_PY tools\ui-ux-pro-max\scripts\search.py "<query>" --domain ux      # UX წესი (DESIGN.md → ინსტრუმენტები)
node tools\hallmark\scripts\sloplint.mjs <შაბლონები> app\static\css\app.css --scope app   # ვიზუალის აუდიტი (Node)
```

## ამოცანის ციკლი

| # | ვინ | რა | სტატუსი ფაილის თავში |
|---|---|---|---|
| 1 | კოორდინატორი | ბრიფი: GitHub Issue ან `docs/tasks/T-NNN-<სახელი>.md` შაბლონიდან (`docs/tasks/_template.md`, PR-ით); შემსრულებელი და QA | 📝 ბრიფი |
| 2 | qa (საჭიროებისას) | ნაწილი 2 „პრომპტი შემსრულებლისთვის“ | ✍️ პრომპტი მზადაა |
| 3 | შემსრულებელი | `git fetch; git switch -c <როლი>/T-NNN-<სახელი> origin/pilot/integration` → ცვლილება → `pytest -q` → commit → `git push -u origin <ბრენჩი>` → `gh pr create --base pilot/integration` | (ფაილს არ ეხება) |
| 4 | დამოუკიდებელი QA (არა ავტორი) | PR-ის ზუსტი SHA-ს ტესტი → ნაწილი 3 „ტესტის ოქმი“ / PR-ის review: `REVIEWED_SHA`, GO / NO-GO | 👀 ჩასაბარებელი ან ↩ დაბრუნდა |
| 5 | ლუკა ან სალომე → დასახელებული აგენტი | თანხმობა „PR #N @ SHA“ → `gh pr merge --match-head-commit` → Render Auto-Deploy → Live SHA და smoke | ✅ ჩაბარდა ან ↩ დაბრუნდა |

უახლესი მდგომარეობა ნებისმიერი ადგილიდან: `git fetch; git show origin/pilot/integration:docs/TASKS.md` და `gh pr list`.
commit-ის აღწერის პირველი ხაზი: `T-NNN: <რა გაკეთდა>` (ან მოკლე აღწერა). PR სავალდებულოა (`.github/pull_request_template.md`).
