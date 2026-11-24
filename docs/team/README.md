# გუნდი: ორი ადამიანი, ოთხი AI აგენტი, ორი კომპიუტერი

| კომპიუტერი | ადამიანი | აგენტი | როლი | საქაღალდე | პორტი |
|---|---|---|---|---|---|
| ლუკასი | ლუკა | ლუკას Claude | **კოორდინატორი** — ამოცანების განაწილება, შემსრულებლისა და QA-ს დანიშვნა (ძველი სახელი lead) | `qc-platforma` | 8200 |
| სალომესი | სალომე | სალომეს Claude (`salome-1`) | **ui** — აწყობა: გვერდები და დიზაინი | `qc-platforma-ui` | 8202 |
| სალომესი | სალომე | სალომეს მეორე Claude (`salome-2`) | **backend** — ფუნქციონალი და თავსებადობა | `qc-platforma-backend` | 8201 |
| სალომესი | სალომე | სალომეს Codex | **qa** — დამოუკიდებელი QA და პრომპტები | `qc-platforma-qa` | 8203 |

ორ კომპიუტერს GitHub-ის პრივატული რეპო აკავშირებს: https://github.com/salomedavitashvilii/qc-platforma-pilot
(Production — `pilot/integration`, Render Auto-Deploy). გუნდი თანაბარია; merge — მხოლოდ PR-ით, დამოუკიდებელი QA-თი,
ლუკასა და სალომეს შეთანხმებით და სალომეს ავტორიზაციით (`AGENTS.md` → „გუნდი და თანამშრომლობა“).
სალომეს კომპიუტერზე სამი აგენტი ერთ clone-ს იყენებს, მაგრამ თითოეულს ცალკე საქაღალდე აქვს (git worktree).

- ვინ რას ცვლის და ამოცანის ციკლი — `AGENTS.md`
- დიზაინის წესები — `DESIGN.md`
- **ლუკას (კოორდინატორის) გზამკვლევი — `docs/team/LEAD.md`; სალომეს გზამკვლევი — `docs/team/SALOME.md`**
- ჩაბარების ჩეკლისტები — `docs/team/checklists/`

## დაყენება — სალომე (ერთხელ)

1. პროგრამები — ადმინის უფლების გარეშე, მომხმარებლის საქაღალდეში:
   - **VS Code-ის გაფართოებები:** `Claude Code` (Anthropic) და `Codex` (OpenAI). CLI მათ მოყვებათ — `agent.bat` თვითონ პოულობს.
   - **Git** (`git --version`; არ არის → PortableGit ან Git for Windows „Install for me only“).
   - **uv** (`winget install astral-sh.uv`) — Python-ს თვითონ ჩამოტვირთავს.
   - **Node.js** — არასავალდებულო, მხოლოდ Hallmark-ის აუდიტისთვის (`docs/team/SALOME.md`).
2. clone იმავე სტრუქტურით: `Desktop\apisaiti\qc-platforma` — მონაცემის მისამართები ამას ეყრდნობა.
3. **მონაცემი git-ით არ გადადის.** `setup.bat`-ს სჭირდება `sheet_config.json`, `QC სამუშაო.xlsx` და `NAPR_Distributor`-ის ფაილები —
   გადაიტანეთ ისე, როგორც სამსახურში დაშვებულია. ტესტებს (`pytest`) მონაცემი არ სჭირდება.
4. ნაბიჯ-ნაბიჯ, Claude-ის დახმარებით: `QC-setup-salome.md` (ლუკამ გამოგიგზავნა).

## გაშვება

- **სალომე:** VS Code → Terminal → Run Task… → **„სალომე: სამივე აგენტი“** — სამი ტერმინალი, თითო აგენტით.
  ხელით: `scripts\team\agent.bat ui salome-1`, `scripts\team\agent.bat backend salome-2`, `scripts\team\agent.bat qa`.
  პირველ გაშვებაზე: ui → `/login` (ანგარიში #1), backend → `/login` (ანგარიში #2, ბმული **InPrivate** ფანჯარაში), qa → Sign in with ChatGPT.
- **ლუკა:** VS Code-ში რეპო → Claude-ის პანელი → `/role coordinator` (ძველი `/role lead` — იგივე).
- `/clear`-ის შემდეგ Claude-ს როლი ავიწყდება → `/role ui` / `/role backend` / `/role qa` / `/role coordinator`.

## შენიშვნები

- **წესები შეთანხმება და hook-ებია, არა სერვერის აკრძალვა.** უფასო GitHub-ის პრივატულ რეპოზე branch protection / ruleset
  არ აღსრულდება; ამისთვის რეპოს მფლობელს GitHub Pro სჭირდება. ლოკალური hook სერვერულ დაცვას ვერ ჩაანაცვლებს.
- **ლიმიტები.** კოორდინატორის ანგარიში ერთია და სხვა პროექტებზეც იხარჯება: კოორდინატორი გეგმავს და ანაწილებს, კოდს
  შემსრულებლები წერენ, QA-ს — სხვა აგენტი. ამოცანებს შორის `/clear`.
