---
description: დამოუკიდებელი QA და შეთანხმებული merge — უსაფრთხოება, ვიზუალი, ლუკასა და სალომეს შეთანხმება, სალომეს ავტორიზაცია
argument-hint: <PR#|T-NNN>
---
ჩასაბარებელია: **$ARGUMENTS** (PR-ის ნომერი; თუ T-NNN — PR მოძებნე: `gh pr list --search "T-NNN"`).
შენ ასრულებ **დამოუკიდებელ QA-ს**: თუ ეს PR შენი (ან შენი სესიის) გაკეთებულია — შეჩერდი და კოორდინატორს სხვა QA სთხოვე.

1. `git fetch origin --prune`; `gh pr view <N>` — ავტორი, base `pilot/integration`, head SHA → `REVIEWED_SHA`.
   თუ PR base-ს ჩამორჩება — ავტორს სთხოვე `git merge origin/pilot/integration` (შენ მის ბრენჩზე push-ს არ აკეთებ).
2. diff: `git diff origin/pilot/integration...<REVIEWED_SHA>` — ამოცანის ფარგლებში? ზონები / საერთო ფაილები (`AGENTS.md`)?
   საიდუმლოებები, რეალური მონაცემი, ახალი ორობითი ფაილი (მხოლოდ სალომეს ვიზუალური დადასტურებით)?
3. შესამოწმებლად ცალკე საქაღალდე — სხვის worktree-ს და მთავარ საქაღალდეს არ ეხები:
   - `git fetch origin pull/<N>/head` და `git worktree add --detach ..\qc-platforma-review FETCH_HEAD`
     (უკვე არსებობს → `git -C ..\qc-platforma-review switch --detach FETCH_HEAD`);
   - იქ: `$env:QCP_DATA_DIR = "<მთავარის მშობელი>\qc-demo-data"; $env:QCP_PORT = "8209"` — **დემო ბაზა**, არა `data\`
     (AGENTS.md → 🔐); Python — `"<მთავარი>\.venv\Scripts\python.exe"`: `-m pytest -q` (მინიმუმ რელევანტური + ველის
     ანონიმურობა: `test_field_operator_identity.py`, `test_dual_role_surveyor_privacy.py`, `test_field_neutral_labels.py`),
     შემდეგ `scripts\run_local.py --no-browser` (ფონზე) და `scripts\smoke_pages.py`.
4. `docs/team/checklists/security.md` — სათითაოდ, diff-ის მიხედვით.
5. `docs/team/checklists/visual.md` — ბრაუზერში http://127.0.0.1:8209 (თუ ბრაუზერის ინსტრუმენტი გაქვს): 1366px და 390px,
   ღია და მუქი თემა, კონსოლი. Hallmark — `DESIGN.md` → ინსტრუმენტები.
6. დასკვნა PR-ში (`gh pr review <N> --comment` ან `--request-changes`, რეალური მონაცემის გარეშე): `REVIEWED_SHA`, ტესტები,
   P0–P3, migration კი/არა, **GO / NO-GO**. კოორდინატორს და სალომეს მოკლედ აცნობე.
7. **merge — მხოლოდ ლუკასა და სალომეს შეთანხმების შემდეგ, სალომეს ცალსახა ავტორიზაციით** („ვადასტურებ merge: PR #N @ <SHA>“
   ან GitHub Approve), რომელშიც შენ ხარ დასახელებული შემსრულებელი. head = `REVIEWED_SHA` და base QA-ს შემდეგ არ შეცვლილა — წინააღმდეგ შემთხვევაში STOP.
   `gh pr merge <N> --merge --match-head-commit <REVIEWED_SHA>` — squash / rebase / `--admin` / `--delete-branch` არა;
   ბრენჩს არ შლი; `main`-ში და `pilot/integration`-ში პირდაპირ push არ ხდება.
8. Render ავტომატურად აკეთებს deploy-ს: Live SHA — `/api/health` → `"commit"` (≤15 წთ, ~1 წთ-ში ერთხელ), smoke (მხოლოდ GET),
   შედეგი კოორდინატორს და სალომეს. ამოცანის სტატუსი (`docs/tasks/`, `docs/TASKS.md`) — შემდეგ PR-ში.
9. სერვერი გააჩერე. `qc-platforma-review` დატოვე შემდეგი შემოწმებისთვის.
