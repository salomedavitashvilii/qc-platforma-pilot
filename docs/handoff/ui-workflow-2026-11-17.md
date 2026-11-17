# UI ← Backend: სამუშაო პროცესის პაკეტი (2026-11-17)

Backend: ბრენჩი `backend/workflow-2026-11` (`1fa99b5`-ზე, Live-ის თავზე). Push / merge / deploy — მხოლოდ სალომეს თანხმობით.
UI-ის ზონა: `app/templates/`, `app/static/`, `app/templating.py`. Backend-ის ფაილებს UI არ ცვლის — რამე თუ აკლია,
დაწერე „სჭირდება backend-ს“. ყველა endpoint უკვე როლით არის დაცული; UI წვდომას არ წყვეტს, მხოლოდ ნახვას.

## 1. სპორადული სიის იმპორტი — `distribution/sporadic.html`, `distribution/_sporadic_preview.html`
* ატვირთვა უცვლელია: `POST /distribution/sporadic/preview` (file + `op_on_<id>` / `op_q_<id>`). 3-სვეტიანი ფაილი
  (`FLD_PAPER_ID`, `CADCODE`, `USER_REAL_NAME`) ავტომატურად „სიის რეჟიმია“ — `pv.mode == "list"`.
* `pv.counts` (სიის რეჟიმი): `rows, valid, empty, duplicates, already, convert, unknown_surveyor, no_manager, overflow,
  problems, ready, assigned` (ძველი გასაღებებიც არის, ნულებით — მიმდინარე შაბლონი არ ტყდება).
* `pv.operators[]`: `operator_id, operator, quota, protocols, blocks[]` — **ბლოკები** თითო ოპერატორზე (ჩვენება სავალდებულო).
* `pv.problem_reasons` [(მიზეზი, რაოდენობა)], `pv.problems[]` {row, protocol, cadcode, surveyor, reason}.
* პრობლემურების ჩამოტვირთვა: `GET /distribution/sporadic/problems/{pv.token}.xlsx` (ღილაკი, როცა `pv.counts.problems`).
* დადასტურება უცვლელია: `POST /distribution/sporadic/confirm` (token). შედეგის შეტყობინება backend-იდანაა.
* ოპერატორების არჩევა: არსებული ჩეკბოქსები (მხოლოდ აქტიური QC ოპერატორი; სხვა → შეცდომა backend-ში).

## 2. QC სია `/qc` — `qc/list.html`, `qc/_table.html`
* ახალი ჩანართები `TABS`-ში: `saved` („შენახული“) და `all` („ყველა“) — `tabs.items()` მათ უკვე ხატავს, `counts[key]`-ით.
* „ყველაში“ რამდენიმე სტატუსი: `?tab=all&state=a&state=b`. მნიშვნელობები და წარწერები — `state_labels`
  (`pending_unsaved`, `pending_saved`, `awaiting_field`, `awaiting_manager`, `awaiting_qcm`, `returned_to_manager`,
  `awaiting_qc`, `closed`); რაოდენობები ჩიპებისთვის — `counts.states[<მნიშვნელობა>]`; არჩეული — `states` (სია).
* „გაგზავნილში“ იგივე `state=` (მისი 4 მდგომარეობა; `counts.sent_states`) — მაგ. „არ ვეთანხმები“ = `awaiting_qcm`.
* „გასავლელში“ `draft=saved|unsaved` (არჩეული — `draft`; `counts.unsaved`, შენახული = `counts.saved`).
* Pagination: `qs(page=N)` სიას სწორად აგზავნის (`state=a&state=b`) — ბმული მხოლოდ `qs`-ით.

## 3. დავა — QC ოპერატორი (`items/detail.html`)
* `awaiting_qcm`-ზე ოპერატორს `acts`-ში აქვს მხოლოდ `comment` (არა `edit` / `request_verdict_change`). ფორმა უკვე
  `comment`-ის არსებული ფორმაა — ცალკე ღილაკი არ სჭირდება; სურვილისამებრ ტექსტი „კომენტარი QC მენეჯერს“.
* QC მენეჯერი კომენტარს ხედავს ისტორიაში (ავტორი, დრო) — როგორც დღეს.

## 4. ოპერატორების სვეტოვანი დიაგრამა — `stats/*` (ECharts, ლოკალური)
* `GET /api/stats/operators?by=day|week|month&<იგივე ფილტრები რაც /api/stats>&state=<state>` — QC მენეჯერი, ადმინი,
  კოორდინატორი, სამსახურის უფროსი (სხვა → 403; ბლოკი არ ჩანს).
* პასუხი: `buckets[]` {key, label, days}; `operators[]` {id, name, active, totals{passed, checked, negative,
  negative_rate, defects, rechecked, daily_avg, active_days, reliable}, series{<მეტრიკა>: [თითო bucket-ზე]}};
  `metrics` {key: {label, unit}}; `unassigned` (ოპერატორი ვერ დადგინდა); `calendar_days`; `reliable_min`.
* მეტრიკის გადამრთველი — კლიენტზე (ერთი მოთხოვნა ყველა მეტრიკით). ერთეული (`unit`) ღერძზე: ოქმი / კოდი / მოვლენა / %.
  `daily_avg` წარწერა: „კალენდარული დღე“. `negative_rate` — `reliable == false` → ფერმკრთალი / „მცირე შერჩევა“.

## 5. Excel
* QC ექსპორტი: `GET /qc/export.xlsx?date_from&date_to&state=…&state=…` — `state` მნიშვნელობები = `state_labels`.
  სტატუსის გარეშე — ძველი ქცევა (გავლილი პერიოდში). თარიღი: გაგზავნილზე — გაგზავნა, გასავლელზე — დანიშვნა.
* სტატისტიკის Excel: არსებული `/stats/export.xlsx` + ფურცელი „ოპერატორები (შედარება)“ (იგივე ფილტრები, `by`).
* რეპორტები (ნიმუშებით): `GET /stats/reports/{daily|weekly|decisions}.xlsx?<ფილტრები>&date_from&date_to&since=YYYY-MM-DD`
  და იგივე JSON-ად `GET /api/stats/reports/{kind}` (გადახედვისთვის). `since` — „სულ“ / საშუალოს დასაწყისი (მაგ. 1 ივლისი).
  წვდომა — როგორც დიაგრამა. ღილაკები სტატისტიკის გვერდზე, მიმდინარე ფილტრების გადაცემით.

## 6. ამზომველის ძებნადი არჩევა — `items/_surveyors_field.html`, `static/js/app.js`
* Backend უცვლელია: `surveyor_options` = [(id, სახელი, გუნდშია?)], ფორმის ველი `surveyors` (≤ 2, backend ამოწმებს).
* UI: ძებნა სახელით და გვარით (ქართული, რეგისტრის / სივრცის გარეშე), კლავიატურა (↑↓ Enter Esc), დუბლიკატის აკრძალვა,
  მესამის აკრძალვა, არჩეულის შემთხვევით წაშლის აკრძალვა, გუნდის ფილტრი + „ყველა ამზომველის ჩვენება“ — შენარჩუნებული.
  JS-ის გარეშეც ფორმა უნდა მუშაობდეს (არსებული select).

## 7. განმეორებითი ხარვეზი (საინფორმაციო) — `items/detail.html`
* `repeat_warnings` (მხოლოდ QC როლებს; სხვებს — `[]`): [{surveyor_id, code, name, count, on_this_item, recent[{item_id,
  protocol, verdict, sent}]}]. ჩვენება: „ამ ამზომველს კოდზე X უკვე N შემთხვევა აქვს“ + ბოლო ოქმების ბმულები
  (`/items/<id>`). მხოლოდ ინფორმაცია — ღილაკი / ავტომატური ვერდიქტი არა.

## 8. პასუხი UI-ის კონტრაქტზე (`UI-BACKEND-contracts-2026-11-17.md`) — Backend-ში დამატებულია
* §1 `GET /api/stats` → `trend_by_operator` [{id, name, checked, active_days, active_day_avg, days[{day, checked, positive,
  negative, recommendation}]}] + `trend_by_operator_range` {date_from, date_to}. დღე = `trend_daily`-ის იგივე (**checked_at**).
  მხოლოდ მონაცემიანი დღეები; დიაპაზონი ≤ 366 დღე. როლები: QC მენეჯერი, ადმინი, კოორდინატორი, სამსახურის უფროსი (სხვას ველი არ აქვს).
  რამდენიმე ოპერატორი: `operator=1&operator=2` (`/api/stats`, რეპორტები).
* „აქტიური დღის საშუალო“ (სალომე): შემოწმებული ÷ დღეები, როცა ≥1 ოქმი შემოწმდა — ეს დასახელება UI-შიც და Excel-შიც.
  (`/api/stats/operators` → `totals.daily_avg` იგივე წესით; `metrics.daily_avg.label` = „აქტიური დღის საშუალო“.)
* §2 QC ექსპორტი: `state` — `D.STATES` (მათ შორის `pending`) + `pending_saved` / `pending_unsaved`; `verdict` — მრავალჯერადი.
  ფაილის სახელში — არჩეული სტატუსები.
* §3 `/qc/disagreements` — QC ოპერატორსაც (მხოლოდ საკუთარი; გადაწყვეტის ღილაკი არ აქვს). მოქმედება
  `action=operator_note_to_qcm` (`comment` სავალდებულო, `once`; `version` საჭირო არ არის) — `acts`-ში ჩნდება მხოლოდ
  საკუთარ `awaiting_qcm` ოქმზე. მოვლენა QC-ის შიდაა (ველს არ ჩანს), მდგომარეობა / ვერდიქტი / რიგი უცვლელია;
  `EVENT_LABELS["operator_note_to_qcm"]` = „QC ოპერატორის კომენტარი QC მენეჯერს“.
* §4 `saved=1|0` — alias (`draft=saved|unsaved`, „გასავლელში“). §6 — ჩანართები `saved` / `all` (`all`-ში `pending`-იც).
* §5 სპორადული: ბლოკებით განაწილება ახლა **ორივე** რეჟიმშია (`sporadic.distribute`); `pv.operators[].blocks` ორივეში.
* §7 რეპორტები: `report_exports` {daily, weekly, decisions: URL} — URL-ს მიმდინარე ფილტრების query ემატება;
  ალტერნატიული ფორმაც მუშაობს: `/stats/report.xlsx?type=…`. A/B — შემოწმებული (checked_at) + აქტიური დღის საშუალო +
  „უარყოფითი გადაწყვეტილებების %“ (უარყოფითი ÷ შემოწმებული; JSON `negative_pct`; „ხარვეზი %“-ად არ დაწეროთ — ნიმუშის ფორმულა დაუდგენელია); B-ს მეორე ფურცელი — კვირის აქტიური დღის საშუალო; „შვებულება / ტექნიკური“ —
  „მონაცემი არ არის“ (JSON: `leave`).
