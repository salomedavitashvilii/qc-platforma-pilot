# UI ← Backend: არქივი, QC ექსპორტი, გუნდები (2026-11-17)

სამი დამოუკიდებელი Backend ბრენჩი (`503dd36`-დან). UI-ის ფაილებს Backend არ ცვლის.

## C. ოქმის წაშლის მოთხოვნა / არქივი — `backend/archive` (flag `QCP_ARCHIVE`, ნაგულისხმევად გამორთული)
გამორთულზე ყველა ქვემოთ ჩამოთვლილი 404-ია და `archive` context = `None` — UI არაფერს აჩვენებს.

**ოქმის გვერდი (`items/detail.html`)** — context `archive`:
`{"can_request": bool, "can_archive": bool, "pending_request": {...}|None, "archived": {...}|None}`
* `can_request` (QC ოპერატორი, საკუთარი გასავლელი, აქტიური მოთხოვნის გარეშე) → ღილაკი „წაშლა“ → ფორმა
  `POST /items/{id}/delete-request` (`reason` — სავალდებულო, textarea). წარმატება / შეცდომა — `ok` / `err` redirect-ით.
* `can_archive` (QC მენეჯერი / ადმინი, გასავლელი) → „წაშლა (არქივი)“ → `POST /items/{id}/archive`
  (`reason` სავალდებულო, `back` — სიის მისამართი; წარმატებისას იქ ბრუნდება).
* `pending_request` → შეტყობინება „წაშლის მოთხოვნა განხილვის მოლოდინშია“ (ვინ, როდის, მიზეზი).
* `archived` → ოქმი არქივშია (მხოლოდ QC მენეჯერი / ადმინი ხედავს): ვინ / როდის / მიზეზი / მოთხოვნა. `acts` ცარიელია.
* `archived` მდგომარეობის წარწერა — `STATE_LABELS["archived"]` = „არქივირებული“.

**„წაშლის მოთხოვნები“ (QC მენეჯერი / ადმინი)** — ახალი გვერდი (მაგ. `/qc/delete-requests`, შაბლონი UI-ისაა):
* `GET /api/qc/delete-requests?status=pending|approved|rejected|all` → `{"requests": [...], "pending": N}`;
  სტრიქონი: `id, item_id, protocol, cadcode, kind, item_state, operator, requested_by, reason, requested_at, status,
  decided_by, decided_at, decision_reason`.
* დამტკიცება / უარყოფა: `POST /qc/delete-requests/{id}/approve` ან `/reject` (`reason` სავალდებულო);
  redirect `/qc/delete-requests` `ok` / `err`-ით (მაგ. „ოქმი უკვე აღარ არის გასავლელი — არქივირება შეუძლებელია“).
* წითელი badge მენიუში: `GET /api/qc/delete-requests/count` → `{"pending": N}` (ან `nav_counts`-ში იგივე რიცხვი).

**არქივი (QC მენეჯერი / ადმინი, მხოლოდ ნახვა)** — `GET /api/qc/archive` → `{"archive": [...]}`;
სტრიქონი: `item_id, protocol, cadcode, kind, requested_by, request_reason, archived_by, archived_by_role, reason,
archived_at, direct` (direct = მოთხოვნის გარეშე). ბმული ოქმის გვერდზე — `/items/{item_id}` (ნახვით).

**იმპორტი:** სპორადულის გადახედვაში `pv.counts.archived` და პრობლემის მიზეზი „ოქმი არქივირებულია (წაშლილი) —
ხელახალი იმპორტი დაბლოკილია“; სისტემური განაწილების გადახედვაში `counts.existing_archived`.

## A. QC Excel ექსპორტი — `backend/export-kind`
`GET /qc/export.xlsx?kind=systematic|sporadic|all&source=new|legacy|all[&date_from&date_to][&state=…][&verdict=…]`
* `kind` ნაგულისხმევი `all`; `source` ნაგულისხმევი `new` (მხოლოდ პლატფორმის ახალი ოქმები).
* თარიღის გარეშე — **სრული** შესაბამისი არჩევანი (ფაილის სახელში `_sruli`); თარიღით — როგორც ადრე.

## B. სტატისტიკა — გუნდები — `backend/stats-teams`
`GET /api/stats` → `teams` (მხოლოდ იქ, სადაც `managers` სექცია ჩანს):
`[{"id", "name", "totals": <managers-ის იგივე სტრიქონი>, "surveyors": [{"id", "name", "checked", "positive",
"negative", "recommendation", "defect_rate", "critical", "critical_rate", "corrected", "corrected_rate", "in_field",
"disputed"}]}]`. ამზომველი — ოქმის მიხედვით (ორი მენეჯერის ოქმებზე — ორივეს ქვეშ). მენეჯერის ჯამი = `totals`
(ამზომველების ჯამს **არ** უდრის — ერთ ოქმზე ორი ამზომველი შეიძლება იყოს).
