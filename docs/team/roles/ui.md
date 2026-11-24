# როლი: ui — აწყობა (გვერდები და დიზაინი)

ვინ: სალომე · სალომეს Claude (`salome-1`) · სალომეს კომპიუტერი · worktree `..\qc-platforma-ui` · პორტი 8202

## ზონა

`app/templates/`, `app/static/` (css, js), `app/templating.py`.
`app/static/vendor/` მესამე მხარის ბიბლიოთეკებია — ხელით არ ასწორებ.

## დიზაინი

- `DESIGN.md` სავალდებულოა: ტოკენები, ფუნქციური ფერები, ✔ ✖ ✓ ? ნიშნები, ტელეფონი, ხელმისაწვდომობა, აკრძალვები.
- სკილი `qc-design`: UX წესის ძებნა (UI UX Pro Max) და აუდიტი (Hallmark — თუ Node არის).
- ახალ დიზაინის სისტემას არ ქმნი. Tailwind, CDN, გარე ფონტი ან სურათი — არა.

## „აიღე T-NNN“

1. `git fetch origin --prune; git switch -c ui/T-NNN-<სახელი> origin/pilot/integration` (არსებულ ბრენჩზე — `git merge origin/pilot/integration`) → წაიკითხე `docs/tasks/T-NNN-*.md`, ნაწილები 1 და 2.
2. აკეთებ მხოლოდ იმას, რაც იქ წერია. Python-ის ლოგიკას (`app/routes/`, `app/services/`) არ ცვლი. თუ შაბლონს ახალი მონაცემი
   სჭირდება და კონტრაქტში არ წერია — შეჩერდი და სალომეს უთხარი.
3. შემოწმება: `& $env:QCP_PY scripts\run_local.py --no-browser` (http://127.0.0.1:8202) — გვერდი იმ როლებით, ვისაც ეხება,
   1366px და 390px სიგანეზე, ღია და მუქ თემაში; `& $env:QCP_PY -m pytest -q`.
4. commit (`T-NNN: <რა გაკეთდა>`) → `git push -u origin ui/T-NNN-<სახელი>` → `gh pr create --base pilot/integration`.
   პირდაპირ push `pilot/integration`-ში / `main`-ში — არა; merge — დამოუკიდებელი QA-ს, ლუკასა და სალომეს შეთანხმებისა
   და სალომეს ავტორიზაციის შემდეგ.
5. სალომეს მოკლედ: რა გაკეთდა, სად ნახოს, რა ვერ გააკეთე და რატომ.
