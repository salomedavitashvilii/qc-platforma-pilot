# -*- coding: utf-8 -*-
"""
საერთო ლექსიკონი — როლები, ვერდიქტები, სტატუსები, პასუხები და მათი წარწერები.

⚠️ ერთადერთი ადგილი, სადაც ეს მნიშვნელობები ჩამოთვლილია: შაბლონები,
   სამუშაო პროცესი, სტატისტიკა და ტესტები მხოლოდ აქედან კითხულობენ.
"""
import datetime as dt

# ── როლები ────────────────────────────────────────────────────────────
COORDINATOR = "coordinator"
HEAD_OF_SERVICE = "head_of_service"
FIELD_MANAGER = "field_manager"
QC_MANAGER = "qc_manager"
QC_OPERATOR = "qc_operator"
SURVEYOR = "surveyor"
ADMIN = "admin"

ROLES = (COORDINATOR, HEAD_OF_SERVICE, FIELD_MANAGER, QC_MANAGER, QC_OPERATOR, SURVEYOR, ADMIN)
ROLE_LABELS = {
    COORDINATOR: "კოორდინატორი",
    HEAD_OF_SERVICE: "სამსახურის უფროსი",
    FIELD_MANAGER: "საველე მენეჯერი",
    QC_MANAGER: "კონტროლის მენეჯერი",
    QC_OPERATOR: "კონტროლის ოპერატორი",
    SURVEYOR: "ამზომველი",
    ADMIN: "ადმინისტრატორი",
}
ROLE_SHORT = {
    COORDINATOR: "კოორდინატორი", HEAD_OF_SERVICE: "სამსახურის უფროსი",
    FIELD_MANAGER: "საველე მენეჯერი", QC_MANAGER: "QC მენეჯერი", QC_OPERATOR: "QC ოპერატორი",
    SURVEYOR: "ამზომველი", ADMIN: "ადმინი",
}
FIELD_ROLES = (FIELD_MANAGER, SURVEYOR)
QC_ROLES = (QC_OPERATOR, QC_MANAGER, ADMIN)

# ── QC ვერდიქტი ───────────────────────────────────────────────────────
POSITIVE = "positive"
NEGATIVE = "negative"
RECOMMENDATION = "recommendation"
CLARIFICATION = "clarification"
VERDICTS = (POSITIVE, NEGATIVE, RECOMMENDATION, CLARIFICATION)
# „დაზუსტება" სტატუსი არ არის — კითხვაა. საბოლოო სტატუსი პასუხის შემდეგ ენიჭება
# და სტატისტიკაში დადებითად **არ** ითვლება (მომხმარებლის წესი, 2026-10-20).
FINAL_VERDICTS = (POSITIVE, NEGATIVE, RECOMMENDATION)
VERDICT_LABELS = {
    POSITIVE: "დადებითი",
    NEGATIVE: "უარყოფითი",
    RECOMMENDATION: "რეკომენდაცია",
    CLARIFICATION: "დაზუსტება",
}
# ძველი ცხრილის ტექსტი → ვერდიქტი
VERDICT_FROM_SHEET = {"დადებითი": POSITIVE, "უარყოფითი": NEGATIVE, "რეკომენდაცია": RECOMMENDATION,
                      "დაზუსტება": CLARIFICATION}

# ── სამუშაო მდგომარეობა (state machine) ───────────────────────────────
PENDING = "pending"                         # დანიშნულია, ჯერ არ გაგზავნილა
AWAITING_FIELD = "awaiting_field"           # ველზე — ამზომველის პასუხის მოლოდინში
AWAITING_MANAGER = "awaiting_manager"       # „არ ვეთანხმები" — საველე მენეჯერის დადასტურება
AWAITING_QCM = "awaiting_qcm"               # არ დათანხმებული — QC მენეჯერის გადაწყვეტილება
RETURNED_TO_MANAGER = "returned_to_manager"  # დაბრუნებულია საველე მენეჯერთან (პასუხობს მხოლოდ მენეჯერი)
AWAITING_QC = "awaiting_qc"                 # ველმა უპასუხა — QC-ის გადამოწმება
CLOSED = "closed"

STATES = (PENDING, AWAITING_FIELD, AWAITING_MANAGER, AWAITING_QCM, RETURNED_TO_MANAGER,
          AWAITING_QC, CLOSED)
STATE_LABELS = {
    PENDING: "გასავლელი",
    AWAITING_FIELD: "ველზე — პასუხის მოლოდინში",
    AWAITING_MANAGER: "მენეჯერის დადასტურება",                 # ყველა ტიპის პასუხზე (2026-11-19)
    AWAITING_QCM: "არ დათანხმებული — QC მენეჯერთან",
    RETURNED_TO_MANAGER: "დაბრუნებულია მენეჯერთან",
    AWAITING_QC: "პასუხი მოვიდა — გადასამოწმებელი",
    CLOSED: "დახურული",
}
# არქივირებული (2026-11-17): წაშლილი გასავლელი ოქმი — ფიზიკური DELETE-ის ნაცვლად. **STATES-ში არ შედის** (ფილტრები,
# ჩანართები, ექსპორტი მას არ ხედავს); ბაზის CHECK — ALL_STATES (scripts/migrate_archive.py)
ARCHIVED = "archived"
ALL_STATES = STATES + (ARCHIVED,)
STATE_LABELS[ARCHIVED] = "არქივირებული"

# დახურვის მიზეზი
CR_POSITIVE = "positive"          # დადებითი ვერდიქტი
CR_CORRECTED = "corrected"        # უარყოფითი → გასწორდა (M)
CR_ACKNOWLEDGED = "acknowledged"  # რეკომენდაცია → გავითვალისწინებთ (M)
CR_QC_ERROR = "qc_error"          # QC მენეჯერი: ველი მართალია → დადებითი + ოპერატორის შეცდომა
CR_BOTH_RIGHT = "both_right"      # QC მენეჯერი: ორივე მართალია → დადებითი, არავის ხარვეზი
CR_CLOSED_NO_FIX = "closed_no_fix"  # უარყოფითი + ველი „გავითვალისწინებთ“ → QC: დაიხურა გამოსწორების გარეშე (2026-11-19)
CLOSE_REASON_LABELS = {
    CR_POSITIVE: "დადებითი",
    CR_CORRECTED: "გასწორდა",
    CR_ACKNOWLEDGED: "გათვალისწინებულია",
    CR_QC_ERROR: "ველი მართალია → დადებითი",
    CR_BOTH_RIGHT: "ორივე მართალია → დადებითი",
    CR_CLOSED_NO_FIX: "დაიხურა გამოსწორების გარეშე",
}

# QC მენეჯერის გადაწყვეტილება არ დათანხმებულზე
QCM_STAND = "stand"
QCM_FIELD_RIGHT = "field_right"
QCM_BOTH_RIGHT = "both_right"
QCM_DECISION_LABELS = {
    QCM_STAND: "ხარვეზი რჩება",
    QCM_FIELD_RIGHT: "ველი მართალია — ოპერატორის შეცდომა",
    QCM_BOTH_RIGHT: "ორივე მართალია",
}

# QC მენეჯერის შეფასება ოპერატორის გავლილ ოქმზე (შეზღუდული სტატისტიკა)
MARK_CORRECT = "correct"
MARK_WRONG = "wrong_defect"
MARK_MISSED = "missed_defect"
MARK_INCOMPLETE = "incomplete_info"
REVIEW_MARKS = (MARK_CORRECT, MARK_WRONG, MARK_MISSED, MARK_INCOMPLETE)
MARK_LABELS = {
    MARK_CORRECT: "სწორია",
    MARK_WRONG: "არასწორი ხარვეზი",
    MARK_MISSED: "გამორჩენილი ხარვეზი",
    MARK_INCOMPLETE: "არასრულყოფილი ინფორმაცია ხარვეზზე",
}
ERROR_MARKS = (MARK_WRONG, MARK_MISSED, MARK_INCOMPLETE)
# ძველი ცხრილის TYPE (V სვეტი) → შეფასება
LEGACY_TYPE_TO_MARK = {"correct": MARK_CORRECT, "false defect": MARK_WRONG,
                       "missed defect": MARK_MISSED}

# ── ფერები ────────────────────────────────────────────────────────────
# ოპერატორის ხედი: ნაცრისფერი / ღია ლურჯი (შენახული) / ღია მწვანე / ყვითელი / მწვანე
def operator_color(state, draft=False):
    if state == PENDING:
        return "draft" if draft else "gray"
    if state == AWAITING_QC:
        return "yellow"
    if state == CLOSED:
        return "green"
    return "lightgreen"        # გაგზავნილია — ველის ან მენეჯერების მხარეს


COLOR_LABELS = {
    "gray": "გასავლელი",
    "draft": "შენახული — ჯერ არ გაგზავნილა",
    "lightgreen": "გაგზავნილია",
    "green": "დასრულებული",
    "yellow": "ველმა უპასუხა — გადასამოწმებელი",
    "orange": "პასუხი სჭირდება",
    "blue": "მენეჯერთან",
}


# ველის ხედი
def field_color(state):
    if state == AWAITING_FIELD:
        return "orange"
    if state in (AWAITING_MANAGER, RETURNED_TO_MANAGER):
        return "blue"
    if state == CLOSED:
        return "green"
    return "lightgreen"


# ── ველის პასუხები ────────────────────────────────────────────────────
R_CORRECTED = "corrected"        # შესწორდა
R_DISAGREE = "disagree"          # არ ვეთანხმები
R_ACKNOWLEDGE = "acknowledge"    # გავითვალისწინებთ
R_ANSWER = "answer"              # პასუხი დაზუსტებაზე
RESPONSE_LABELS = {
    R_CORRECTED: "შესწორდა",
    R_DISAGREE: "არ ვეთანხმები",
    R_ACKNOWLEDGE: "გავითვალისწინებთ",
    R_ANSWER: "პასუხი დაზუსტებაზე",
}
# ველის პასუხის მკაფიო ნიშანი სიებსა და ბარათზე
RESPONSE_STYLE = {R_CORRECTED: "ok", R_DISAGREE: "bad", R_ACKNOWLEDGE: "info", R_ANSWER: "cla"}
RESPONSE_ICONS = {R_CORRECTED: "✔", R_DISAGREE: "✖", R_ACKNOWLEDGE: "✓", R_ANSWER: "?"}
RESPONSE_FROM_SHEET = {"შესწორდა": R_CORRECTED, "გასწორდა": R_CORRECTED,
                       "არ ვეთანხმები": R_DISAGREE, "გავითვალისწინებთ": R_ACKNOWLEDGE,
                       "გავითვალისწინე": R_ACKNOWLEDGE, "გავითვალისწინებ": R_ACKNOWLEDGE}

# ნაგულისხმევი: რომელი პასუხია დაშვებული რომელ ვერდიქტზე (ადმინს შეუძლია შეცვალოს)
DEFAULT_ALLOWED_RESPONSES = {          # ლუკა, 2026-10-26: რეკომენდაციაზე — სამივე; დაზუსტებაზე — მხოლოდ კომენტარი
    NEGATIVE: [R_CORRECTED, R_ACKNOWLEDGE, R_DISAGREE],   # + „გავითვალისწინებთ“ (სალომე, 2026-11-17; ბაზაში — admin/settings)
    RECOMMENDATION: [R_CORRECTED, R_ACKNOWLEDGE, R_DISAGREE],
    CLARIFICATION: [R_ANSWER],
}

# ── სახეობა ───────────────────────────────────────────────────────────
SYSTEMATIC = "systematic"
SPORADIC = "sporadic"
KIND_LABELS = {SYSTEMATIC: "სისტემური", SPORADIC: "სპორადული"}

# ── ოქმზე მიბმული ადამიანები ──────────────────────────────────────────
P_SURVEYOR = "surveyor"
P_MANAGER = "manager"

# ── მოვლენები (ისტორია) ───────────────────────────────────────────────
EVENT_LABELS = {
    "assigned": "დაინიშნა ოპერატორზე",
    "reassigned": "გადანაწილდა",
    "review_saved": "შენახულია (გაუგზავნელი)",
    "sent": "გაიგზავნა",
    "edited": "შეიცვალა გაგზავნის შემდეგ",
    "verdict_changed": "სტატუსი შეიცვალა (QC მენეჯერი)",
    "verdict_change_requested": "მოთხოვნილია სტატუსის შეცვლა",
    "verdict_change_approved": "სტატუსის შეცვლა დადასტურდა",
    "verdict_change_rejected": "სტატუსის შეცვლა უარყოფილია",
    "field_responded": "ველის პასუხი",
    "manager_approved": "მენეჯერმა დაადასტურა „არ ვეთანხმები“",
    "manager_rejected": "მენეჯერმა ამზომველს დაუბრუნა",
    "manager_responded": "მენეჯერის პასუხი",
    "state_migrated": "ტექნიკური გადაყვანა — ველზე, მენეჯრის დადასტურებით",
    "state_migration_reverted": "ტექნიკური გადაყვანის გაუქმება",
    "qcm_stand": "QC მენეჯერი: ხარვეზი რჩება",
    "qcm_field_right": "QC მენეჯერი: ველი მართალია",
    "qcm_both_right": "QC მენეჯერი: ორივე მართალია",
    "qc_confirmed": "QC-მ დაადასტურა",
    "qc_returned": "QC-მ დააბრუნა — არ არის გასწორებული",
    "qc_closed_no_fix": "QC: დაიხურა გამოსწორების გარეშე",
    "clarification_resolved": "დაზუსტდა — მიენიჭა სტატუსი",
    "clarify_again": "დამატებითი კითხვა",
    "qc_reviewed": "QC მენეჯერის შეფასება",
    "manager_assigned": "მიეწერა მენეჯერი",
    "converted_to_sporadic": "გადავიდა სპორადულში",
    "comment": "კომენტარი",
    "operator_note_to_qcm": "QC ოპერატორის კომენტარი QC მენეჯერს",
    "qcm_returned_to_operator": "QC მენეჯერმა დაუბრუნა QC ოპერატორს ხელახლა განსახილველად",   # 2026-11-20
    "operator_resubmitted": "QC ოპერატორმა დაასრულა ხელახალი განხილვა",
    "operator_returned_to_field": "QC ოპერატორმა დაუბრუნა ამზომველს — შენიშვნით",               # 2026-11-21
    "return_note_edited": "დაბრუნების შენიშვნა შეიცვალა",                                       # T-047
    "delete_requested": "წაშლის მოთხოვნა",
    "delete_rejected": "წაშლის მოთხოვნა უარყოფილია",
    "archived": "ოქმი არქივირებულია (წაშლილი)",
    "restored": "ოქმი აღდგენილია არქივიდან",                                                   # T-071
    "surveyor_assigned": "ამზომველი მიეთითა ხელით (სპორადული)",
    "decision_change_requested": "გადაწყვეტილების შეცვლის მოთხოვნა",
    "decision_change_rejected": "გადაწყვეტილების შეცვლის მოთხოვნა უარყოფილია",
    "decision_change_void": "გადაწყვეტილების შეცვლის მოთხოვნა ბათილია",
    "decision_changed": "QC-მ გადაწყვეტილება შეცვალა",
    "legacy_import": "გადმოტანილია ძველი ცხრილიდან",
    # T-063: „არ ვეთანხმები“ → ჯერ QC ოპერატორთან (services/dispute_operator)
    "dispute_to_operator": "„არ ვეთანხმები“ გადაეცა QC ოპერატორს",
    "operator_dispute_stand": "QC ოპერატორი: ხარვეზი რჩება — გადაეცა QC მენეჯერს",
    "operator_dispute_field_right": "QC ოპერატორი: ველი მართალია",
    "dispute_operator_reverted": "„არ ვეთანხმები“ დაუბრუნდა QC მენეჯერს (ტექნიკური)",
    "operator_dispute_note": "QC ოპერატორის განმარტება („ველი მართალია“)",
    "qcm_note_to_operator": "QC მენეჯრის შენიშვნა ოპერატორისთვის",
}

SEVERITY_LABELS = {"Critical": "კრიტიკული", "Major": "მნიშვნელოვანი"}

# ── ველისთვის კონტროლი ანონიმურია (ლუკა, 2026-10-26) ─────────────────
# ამზომველს და საველე მენეჯერს QC ოპერატორის / QC მენეჯერის სახელი არსად უჩანს — მხოლოდ ეს წარწერა
QC_ANON_LABEL = "ხარისხის კონტროლი"

# ველს QC-ის როლიც არ უჩანს (ლუკა, 2026-10-27, T-031): ველის გვერდებზე, წერილში და API-ში
# „QC მენეჯერი“, „QC ოპერატორი“, „ოპერატორის შეცდომა“ — არა. გამონაკლისი — „შესახებ“ გვერდი.
# ქვემოთ — მხოლოდ ის წარწერები, რომლებიც სრულისგან განსხვავდება; დანარჩენი იგივეა.
FIELD_EVENT_LABELS = {**EVENT_LABELS,
    "verdict_changed": "სტატუსი შეიცვალა",
    "qcm_stand": f"{QC_ANON_LABEL}: ხარვეზი რჩება",
    "qcm_field_right": f"{QC_ANON_LABEL}: ველი მართალია",
    "qcm_both_right": f"{QC_ANON_LABEL}: ორივე მართალია",
    "qc_reviewed": f"{QC_ANON_LABEL}: შეფასება",
    # 🔐 P1 (2026-11-21): ველს QC-ის შიდა როლი (ოპერატორი / მენეჯერი) არ უჩანს — მხოლოდ „ხარისხის კონტროლი“
    "operator_returned_to_field": f"{QC_ANON_LABEL}: დაბრუნდა შენიშვნით",
    "return_note_edited": f"{QC_ANON_LABEL}: დაბრუნების შენიშვნა შეიცვალა",   # T-047
    "operator_dispute_field_right": f"{QC_ANON_LABEL}: ველი მართალია",          # T-063
}
FIELD_STATE_LABELS = {**STATE_LABELS, AWAITING_QCM: "არ დათანხმებული — ხარისხის კონტროლთან"}
FIELD_QCM_DECISION_LABELS = {**QCM_DECISION_LABELS, QCM_FIELD_RIGHT: "ველი მართალია"}


def labels(role):
    """მოვლენის, სტატუსისა და გადაწყვეტილების წარწერები მნახველის როლით: ველს — ნეიტრალური, სხვას — სრული."""
    if role in FIELD_ROLES:
        return {"EVENT_LABELS": FIELD_EVENT_LABELS, "STATE_LABELS": FIELD_STATE_LABELS,
                "QCM_DECISION_LABELS": FIELD_QCM_DECISION_LABELS}
    return {"EVENT_LABELS": EVENT_LABELS, "STATE_LABELS": STATE_LABELS,
            "QCM_DECISION_LABELS": QCM_DECISION_LABELS}

# ── სიები: რამდენი ჩანაწერი გვერდზე (T-068a, ლუკა 2026-12-03: 5 / 10 / 15 / 20 / 25, ნაგულისხმევი 10) ──
PAGE_SIZE_OPTIONS = (5, 10, 15, 20, 25)
PAGE_SIZE_MIN, PAGE_SIZE_MAX, PAGE_SIZE_DEFAULT = 5, 25, 10

# ── ოპერატორების რეპორტი (ლუკა, 2026-10-26) ──────────────────────────
# მხოლოდ ორშ–პარ; „საშუალო ...-დან“ — ფიქსირებული თარიღიდან; „კვირები“ — ნაგულისხმევად ბოლო 4
REPORT_SINCE = dt.date(2026, 7, 1)
# გეგმის შესრულება (სალომე, 2026-12-10): სტანდარტული დღიური ნორმა თარიღით. ახალი ნორმა — ახალი ხაზი (დაწყების თარიღით);
# ძველი დღეები თავის ნორმას ინარჩუნებს. services/plan_fulfilment.norm()
PLAN_NORM_BASE = 25                                   # 2026-07-01-მდე
PLAN_NORMS = ((dt.date(2026, 7, 1), 35),)             # (დაწყება, ოქმი დღეში) — ზრდადი რიგით
PLAN_ZERO_KINDS = ("vacation", "sick_leave", "day_off")   # შვებულება / ბიულეტინი / დეიოფი → 0% ვალდებულება
REPORT_WEEKS_DEFAULT = 4

# ხელით შესწორება (QC მენეჯერი / ადმინი). ADJ_COUNT რაოდენობას ცვლის, დანარჩენი — დღის სტატუსია
ADJ_COUNT = "count"          # +/−, მაგ. ერთს მოაკლო, მეორეს დაუწერო
ADJ_VACATION = "vacation"
ADJ_SICK = "sick_leave"
ADJ_DUTY = "duty"
ADJ_DAY_OFF = "day_off"
ADJ_TECHNICAL = "technical"  # ტექნიკური თანამშრომელი — მხოლოდ რეპორტისთვის, როლს / უფლებას არ ცვლის (2026-11-18)
REPORT_ADJ_KINDS = {
    ADJ_COUNT: "შესწორება",
    ADJ_VACATION: "შვებულება",
    ADJ_SICK: "ბიულეტინი",
    ADJ_DUTY: "სამსახურეობრივი დავალება",
    ADJ_DAY_OFF: "დეიოფი",
    ADJ_TECHNICAL: "ტექნიკური",
}
ADJ_STATUS_KINDS = (ADJ_VACATION, ADJ_SICK, ADJ_DUTY, ADJ_DAY_OFF, ADJ_TECHNICAL)   # რიგი = უპირატესობა, თუ კვირაში რამდენიმეა

# ── Distributor-ის Excel-ის იმპორტი (T-035) ──────────────────────────
# Pilot-ის მონაწილეები: Setting[PILOT_IMPORT_SETTING] = {"operators": [user_id…], "managers": [user_id…]}
PILOT_IMPORT_SETTING = "pilot_import_people"
IMPORT_KIND_DISTRIBUTOR = "distributor_xlsx"          # ImportRun.kind
IMPORT_SOURCE_DISTRIBUTOR = "napr_distributor_xlsx"   # QcEvent.data["source"]
# ხაზის შედეგი → წარწერა (რიგი = ანგარიშის რიგი)
IMPORT_OUTCOMES = {
    "new": "ახალი — შემოვა",
    "same": "უკვე არის — იგივე განაწილებით",
    "conflict_operator": "კონფლიქტი — სხვა ოპერატორზეა",
    "conflict_manager": "კონფლიქტი — სხვა მენეჯერზეა",
    "locked": "უკვე სამუშაოშია — არ იცვლება",
    "dup_in_file": "ფაილში მეორდება — ერთად ითვლება",
    "dup_in_file_conflict": "ფაილში მეორდება სხვადასხვა განაწილებით",
    "invalid_protocol": "ოქმის ნომერი არასწორია",
    "invalid_cadcode": "საკადასტრო კოდი არასწორია",
    "empty_operator": "ოპერატორი ცარიელია",
    "unknown_operator": "ოპერატორი ვერ მოიძებნა",
    "out_of_pilot_operator": "ოპერატორი Pilot-ში არ არის",
    "empty_manager": "მენეჯერი ცარიელია",
    "unknown_manager": "მენეჯერი ვერ მოიძებნა",
    "out_of_pilot_manager": "მენეჯერი Pilot-ში არ არის",
    "blank": "ცარიელი ხაზი",
    "race_skipped": "ჩაწერისას უკვე არსებობდა",
    "exists_other_protocol": "უკვე არსებობს სხვა ოქმით",          # T-043 — გამოტოვება, არა შეცდომა
}
# ჯგუფი ფერისთვის: ok — შემოვა, info — უცვლელი, warn — კონფლიქტი, bad — უარყოფილი
IMPORT_OUTCOME_STYLE = {
    "new": "ok", "same": "info", "locked": "info", "dup_in_file": "info", "blank": "info",
    "race_skipped": "info", "exists_other_protocol": "info", "conflict_operator": "warn", "conflict_manager": "warn",
    "dup_in_file_conflict": "warn",
    **{k: "bad" for k in ("invalid_protocol", "invalid_cadcode", "empty_operator", "unknown_operator",
                          "out_of_pilot_operator", "empty_manager", "unknown_manager",
                          "out_of_pilot_manager")},
}
IMPORT_MAX_MB = 10
IMPORT_MAX_ROWS = 50_000
IMPORT_SAMPLE_LIMIT = 50
# დადასტურების ტექსტი — ჩეკბოქსის წარწერა და აუდიტის ჩანაწერი ერთი წყაროდან
IMPORT_FINAL_CONFIRM_TEXT = ("ვადასტურებ, რომ ეს ფაილი Distributor-ში საბოლოოდ შესრულებულ (კონტროლის ცხრილში ჩაწერილ) "
                             "განაწილებას შეესაბამება და არა მხოლოდ გადახედვას.")
