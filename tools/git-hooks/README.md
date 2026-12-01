# Git hook-ები — რეალური მონაცემისა და საიდუმლოებების დაცვა

Hook-ები git-ში ავტომატურად **არ** ვრცელდება. ყოველ ახალ clone-ზე ერთხელ დააყენეთ (worktree-ები იმავე hook-ებს იყენებენ).

| Hook | რას ბლოკავს |
|---|---|
| `pre-commit` | `data*/`, `raw/`, `uploads/`, `exports/`, `output/`, `.session_secret`, `.env*` (გარდა `.env.example`-ისა), ბაზები (`*.db`, `*.sqlite`), `*.jsonl`, `*.xlsx`, `*.log`, credentials/key ფაილები; საიდუმლოს მსგავსი მნიშვნელობა ცვლილებაში (Google client secret / API key, private key, Apps Script URL, `pqcv_` key, პაროლიანი `postgres://` მისამართი, token-ები); 5 MB-ზე დიდი ფაილი |
| `pre-push` | push ლუკას რეპოში (`lnukradze`); ბრენჩის გარდა სხვა ref (`refs/codex/*`, `refs/remotes/*`, tag-ები); ბრენჩის წაშლა; force / non-fast-forward; push `main`-ში `QCP_ALLOW_MAIN_PUSH=1`-ის გარეშე; პირდაპირი push `pilot/integration`-ში (Production) `QCP_ALLOW_PROD_PUSH=1`-ის გარეშე; commit-ები რეალური მონაცემით ან საიდუმლოთი (იგივე წესები, რაც `pre-commit`-ში) |

## დაყენება (PowerShell, რეპოს ძირიდან)

```powershell
$git = "$env:LOCALAPPDATA\Programs\PortableGit\cmd\git.exe"
$hooks = Join-Path (& $git rev-parse --git-common-dir) "hooks"
Copy-Item tools\git-hooks\pre-commit, tools\git-hooks\pre-push $hooks -Force
& $git ls-files --eol tools/git-hooks/    # i/lf w/lf — CRLF-ით sh hook-ი არ იმუშავებს
```

## წესები

- `--no-verify` **აკრძალულია** (`AGENTS.md`). hook-მა თუ შეაჩერა, ფაილი ან ცვლილება გამოიტანეთ; წესის შეცვლა — მხოლოდ PR-ით, ლუკას ან სალომეს თანხმობით (ერთის საკმარისია), ამ საქაღალდეში.
- `main`-ში push — მხოლოდ ლუკას ან სალომეს თანხმობით (ერთის საკმარისია), ერთი ბრძანებისთვის: `$env:QCP_ALLOW_MAIN_PUSH = "1"; git push origin main; Remove-Item Env:QCP_ALLOW_MAIN_PUSH`.
- `pilot/integration` = Production (Render Auto-Deploy). ცვლილება შედის მხოლოდ PR-ით: დამოუკიდებელი QA (სხვა აგენტი, არა ავტორი) და ლუკას ან სალომეს თანხმობის (ერთის საკმარისია) შემდეგ merge-ს აკეთებს თანხმობაში დასახელებული აგენტი (`gh pr merge`, სერვერზე — hook-ს არ ეხება). პირდაპირი push — მხოლოდ საგანგებო შემთხვევაში, თანხმობით, ერთი ბრძანებისთვის: `$env:QCP_ALLOW_PROD_PUSH = "1"; git push origin <sha>:refs/heads/pilot/integration; Remove-Item Env:QCP_ALLOW_PROD_PUSH`.
- hook-ის ტექსტი მხოლოდ ASCII და LF (`.gitattributes`: `tools/git-hooks/* text eol=lf`).
- hook-ი დამხმარეა და არა ერთადერთი დაცვა: რეალური მონაცემი ყოველთვის რეპოს **გარეთ** ინახება.
