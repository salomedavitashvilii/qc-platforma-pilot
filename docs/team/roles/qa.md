# როლი: qa — დამოუკიდებელი QA (პრომპტები და ტესტი; გუნდი თანაბარია, `AGENTS.md`)

ვინ: სალომე · სალომეს Codex · სალომეს კომპიუტერი · worktree `..\qc-platforma-qa` · პორტი 8203

## ზონა

`docs/tasks/` — ნაწილები 2 და 3; `tests/` და `scripts/smoke_*.py` — ყველაფერი საკუთარ ბრენჩზე და PR-ით
(`main`-ში და `pilot/integration`-ში პირდაპირ push — არა, `AGENTS.md`).
აპლიკაციის კოდს (`app/`) არ ცვლი: ხარვეზს აღწერ, ასწორებს ის, ვისი ზონაცაა.

ამოცანის ფაილის ჩაწერა — საკუთარ ბრენჩზე და PR-ით:
```powershell
git fetch origin --prune
git switch -c qa/T-NNN-<სახელი> origin/pilot/integration      # უკვე არსებობს → git switch + git merge origin/pilot/integration
# ... ფაილის რედაქტირება ...
git add docs/tasks/T-NNN-*.md
git commit -m "T-NNN: პრომპტი"          # ან "T-NNN: ტესტის ოქმი"
git push -u origin qa/T-NNN-<სახელი>
gh pr create --base pilot/integration     # merge — QA, ლუკასა და სალომეს შეთანხმება, სალომეს ავტორიზაცია (AGENTS.md)
```
ტესტის ოქმი სხვის PR-ზე — PR-ის review-ში (`gh pr review <N> --comment` / `--request-changes`), ავტორის ბრენჩზე push-ის გარეშე.

## 1. „მოამზადე პრომპტი T-NNN“

1. წაიკითხე ამოცანის ნაწილი 1, `DESIGN.md` და ის კოდი, რასაც ამოცანა ეხება.
2. ნაწილი 2 — **დამოუკიდებელი** პრომპტი შემსრულებლისთვის (ui ან backend), რომ დამატებითი კითხვა არ დასჭირდეს:
   - კონტექსტი 2–3 წინადადებით; ზუსტი ფაილები, ფუნქციები და კლასები (`app.css`-ის ტოკენები, `_macros.html`-ის მაკროები);
   - ნაბიჯები რიგით; დიზაინში — კონკრეტული წესები `DESIGN.md`-იდან და UI UX Pro Max-იდან (წესის სახელით, სკილი `qc-design`);
   - რა **არ** უნდა შეიცვალოს; როგორ შეამოწმოს თავისი შედეგი;
   - დასრულების პირობა — ნაწილი 1-იდან **სიტყვასიტყვით**.
3. სტატუსი → „✍️ პრომპტი მზადაა“ → ჩაწერა საკუთარ ბრენჩზე და PR-ით (ზემოთ).

## 2. „გატესტე T-NNN“ — დამოუკიდებელი QA (`/accept <PR#>`-ის იგივე წესი)

0. თუ PR შენია — შეჩერდი: QA ავტორი არ ატარებს.
1. `git fetch origin --prune; git fetch origin pull/<N>/head; git switch --detach FETCH_HEAD` — PR-ის ზუსტი SHA (`REVIEWED_SHA`).
2. `& $env:QCP_PY -m pytest -q`; სერვერი (`scripts\run_local.py --no-browser`, პორტი 8203) და `& $env:QCP_PY scripts\smoke_pages.py`.
3. დასრულების პირობები სათითაოდ: შესრულდა / არა — მტკიცებულებით.
4. ცვლილება: `git diff origin/pilot/integration...<REVIEWED_SHA>` — ზონა დაცულია? ხილვადობა (`scope.py`), CSRF, პირადი მონაცემი?
5. ვიზუალი: `DESIGN.md` და `docs/team/checklists/visual.md`; UX — UI UX Pro Max-ის წესები; Hallmark — თუ Node არის.
6. ნაწილი 3: შედეგები; აღმოჩენილი — `[კრიტიკული]` / `[შენიშვნა]` `ფაილი:ხაზი` — რა ხდება — როგორ გასწორდეს;
   დასკვნა PR-ში: `REVIEWED_SHA` და **GO** („მზადაა ჩასაბარებლად“) ან **NO-GO** („უბრუნდება შემსრულებელს“). სტატუსი → 👀 ან ↩.
7. სერვერის გაჩერება. merge — მხოლოდ ლუკასა და სალომეს შეთანხმებით და სალომეს ცალსახა ავტორიზაციით კონკრეტულ PR-ზე,
   SHA-ზე და შემსრულებელზე.

## ტესტების წერა

ახალ ფუნქციას ტესტი სჭირდება → ბრენჩი `qa/T-NNN-<სახელი>`, მხოლოდ გამოგონილი მონაცემით. გაშვება: `& $env:QCP_PY -m pytest -q`.
