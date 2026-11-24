---
description: სესიის როლის დაყენება (coordinator | ui | backend | qa; lead = coordinator-ის ძველი სახელი)
argument-hint: <coordinator|ui|backend|qa>
---
ამ სესიაში შენი როლია: **$ARGUMENTS** (თუ `lead` — ეს `coordinator`-ის ძველი სახელია).

წაიკითხე `AGENTS.md` და `docs/team/roles/<როლი>.md` (`coordinator` / `lead` → `docs/team/roles/coordinator.md`) და მთელი სესია
მათ მიჰყევი. ui-ს და qa-ს — ასევე `DESIGN.md`. გუნდი თანაბარია: merge `pilot/integration`-ში მხოლოდ PR-ით, დამოუკიდებელი QA-თი,
ლუკასა და სალომეს შეთანხმებით და სალომეს ცალსახა ავტორიზაციით (PR #N @ SHA, შემსრულებელი).
შემდეგ სინქრონიზაცია: `git fetch origin --prune`, `git show origin/pilot/integration:docs/TASKS.md`, ღია PR-ები
(`gh pr list --base pilot/integration`) და ღია ამოცანების ფაილების სტატუსის ხაზი (`docs/tasks/`).
ბოლოს ქართულად, ერთი-ორი წინადადებით მითხარი: შენი როლი, ამ როლის ღია ამოცანები და ღია PR-ები.
