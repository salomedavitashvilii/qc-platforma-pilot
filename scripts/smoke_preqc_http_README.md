# სინთეტიკური Pre-QC HTTP QA

სკრიპტი მუშაობს მხოლოდ გამოგონილი ჩანაწერებით და ახალ SQLite ბაზაზე.
არ იყენებს Validator-ის runtime საქაღალდეს, არსებულ `.env`-ს, checkpoint-ს,
Hosted Sync-ს, REDI-ს, SLR-ს ან გარე სერვისებს. ორიგინალ `pilot_sync`-დან
კითხულობს მხოლოდ ექვს Python ფაილს და უცვლელ ასლს უშვებს იზოლირებულ გარემოში.

## გაშვება Claude-ის გარემოში

სამუშაო საქაღალდე უნდა იყოს `pilot-qa-next`. საჭიროა Python 3.11/3.12 და
Pilot-ის `requirements.txt`-ში მითითებული პაკეტები, მათ შორის httpx/uvicorn/jsonschema.
არსებული Python-ის გამოყენებისას ჯერ გადაამოწმეთ მისი გზა; სკრიპტი არაფერს აყენებს.

PowerShell-ის მაგალითი (მხოლოდ ავტორიზებული გაშვებისას):

```powershell
Set-Location 'C:\Users\SDAVITASHVILI\Desktop\qc-pilot\pilot-qa-next'
$qaPython = 'C:\Users\SDAVITASHVILI\Desktop\qc-pilot\qc-platforma-pilot-preqc\.venv\Scripts\python.exe'
$qaWorkBase = Join-Path (Get-Location).Path ('.qa-preqc-http-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $qaWorkBase -ErrorAction Stop | Out-Null
& $qaPython -B scripts\smoke_preqc_http.py --work-base $qaWorkBase --sender-root 'C:\Users\SDAVITASHVILI\Downloads\PreQC-pilot-sync\PreQC-pilot-sync'
$qaExitCode = $LASTEXITCODE
Write-Output ('QA exit code: ' + $qaExitCode)
```

Access denied-ისას გაჩერდით. არ შეცვალოთ ACL, sandbox ან მისი დაცვის რეჟიმი.
მშობელი base საქაღალდე თავად უნდა არსებობდეს; სკრიპტი ამოწმებს, რომ ის ამ
worktree-ის პირდაპირი `.qa-*` ქვე-საქაღალდეა და Git მას უგულებელყოფს.
იგი ყოველთვის ქმნის ახალ `run-*` შვილს და არაფერს შლის/გადააწერს ძველ გაშვებაში.

## უსაფრთხო lifecycle

1. ყველა მონაცემი, კონფიგურაცია, SQLite, input, state, lock და log ინახება ახალ run-ში.
   მხოლოდ სატესტო პროცესსა და მის შვილებს გადაეცემა TEMP/TMP/TMPDIR ამ run-ის გზით.
   ეს არის ნებადართული worktree-ის დროებითი სივრცე და არა რეალურ Temp-ზე წვდომის გაფართოება.
2. `QCP_AGENT=1`-ით მოწმდება კონფიგურაციის ფაქტობრივი გზები ბაზის იმპორტამდე.
   სხვა ბაზაზე მიმართვისას შესრულება წყდება. API კონტრაქტი არ იცვლება.
3. იქმნება ხუთი ძირითადი როლისა და ორი უცხო საველე მომხმარებლის სინთეტიკური ანგარიშები,
   ერთი მათთან დაკავშირებული გამოგონილი საქმე და მხოლოდ ამ ბაზისთვის დროებითი Bearer.
   raw ტოკენი რჩება მეხსიერებაში/შვილი პროცესის გარემოში; ფაილში ან კონსოლში არ იწერება.
4. uvicorn ეშვება მხოლოდ `127.0.0.1`-ზე, თავისუფალ პორტზე, reload/access log-ის გარეშე.
   გამგზავნში HTTP გამონაკლისი ჩართულია მხოლოდ ამ loopback URL-ისთვის.
5. ცარიელ JSONL-ზე სრულდება `--arm`, `--arm --apply`, შემდეგ ემატება სრული
   Validator-ის წყაროს ფორმატის ჩანაწერი და სრულდება dry-run/once.
6. ძირითადი სცენარების შემდეგ ცალკე loopback fault სერვერები ამოწმებენ timeout,
   503, 429/Retry-After-ს, checkpoint-ის შენარჩუნებას, ვადამდე არგაგზავნას და 201 აღდგენას.
   გამოიყენება რეალური HTTP კლიენტი; retry საათი კონტროლდება ლოდინის შესამცირებლად.
   ეს არ წარმოადგენს Render-ის ან Pilot API-ის ინფრასტრუქტურული შეცდომების ტესტს.
7. `finally` დამოუკიდებლად ცდილობს ტოკენის გაუქმებას, HTTP 401 დადასტურებას,
   სერვერის შეჩერებას, პორტის დახურვის, lock-ის მოხსნისა და ორიგინალი კოდის ჰეშების შემოწმებას.
   ერთ cleanup ნაბიჯზე მარცხი სხვა cleanup ნაბიჯებს არ აჩერებს.
8. `report.json` შეიცავს დანომრილ შედეგებსა და ზუსტ PASS/FAIL დათვლას.
   ნებისმიერი ჩავარდნა/შეცდომა იძლევა არანულოვან exit code-ს. ტესტი პირველი
   functional მარცხისას წყვეტს შემდგომ სცენარებს, cleanup მაინც სრულდება;
   შეუსრულებელი შემოწმებები PASS-ად არ ითვლება.

სკრიპტი გენერირებულ run-ს შეგნებულად ტოვებს აუდიტისთვის. ის Git-ისგან გამორიცხულია.
არ გაუშვათ `git add -f` მასზე. წაშლა მხოლოდ ცალკე გადაწყვეტილებით, გაჩერებული
პროცესებისა და ზუსტი run-ის აბსოლუტური გზის გადამოწმების შემდეგ.

თუ პროცესი ძალით შეწყდა ან კომპიუტერი გამოირთო, `finally` გარანტირებული არ არის.
ხელახლა გაშვება ყოველთვის ახალი run-ით დაიწყეთ. ძველ run-ში დარჩენილი ტოკენის
გაუქმება მხოლოდ მის SQLite-ზე იზოლირებული პარამეტრებით უნდა შესრულდეს;
არ გაუშვათ credential სკრიპტი ნაგულისხმევი მონაცემის მისამართებით.

## დაფარვა და ზღვარი

- 201, 200 duplicate, 409 conflict; უცვლელი ორიგინალი და ორი snapshot.
- Admin, Surveyor, Field Manager; QC Operator/QC Manager აკრძალვები.
- სხვის საქმეზე სია და პირდაპირი detail; Admin-only received URL ყველა როლით.
- snapshot-ის ორივე ID/ქულის წყვილი და რიგი ბაზაში და viewer-scoped სერვისში;
  HTML-ში ორივე timestamp/ქულა და რიგი. ID-ები პროდუქტის HTML-ში არ იბეჭდება.
- no-store ყველა შემოწმებულ list/detail პასუხზე; credential revocation/cleanup.
- timeout/503/429 retry ცალკე სინთეტიკურ HTTP fixture-ზე.

არ მოიცავს PostgreSQL/Render/HTTPS-ს, ბრაუზერის ვიზუალს, concurrent requests-ს,
restart/crash recovery-ს, max-attempts exhaustion-ს ან validation_id-ის შეჯახების გამოსწორებას.
რეალურ გარემოში გადასვლის დასტური არ არის.
