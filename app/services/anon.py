# -*- coding: utf-8 -*-
"""
კონტროლის ანონიმურობა ველისთვის (ლუკას გადაწყვეტილება, OPEN_QUESTIONS).

  • ველის მნახველი (ამზომველი, საველე მენეჯერი) + QC მოქმედება (ოპერატორი, ადმინი)
    → D.QC_ANON_LABEL („ხარისხის კონტროლი");
  • ✅ გამონაკლისი (სალომე, 2026-12-24): **QC მენეჯერის როლით შესრულებული** მოქმედება ველს ავტორის სრული
    სახელით და როლით („QC მენეჯერი") ჩანს — ძველ და ახალ მოვლენაზე, თუ მოქმედების როლი ჩანაწერშია;
  • სხვა ყველა შემთხვევა → სრული სახელი. ანონიმურობა ერთმხრივია: QC ველის სახელს ხედავს.

როლი — კონკრეტული მოქმედების (`actor_role`), არა მომხმარებლის ყველა როლი: მრავალროლიანი
მომხმარებლის ველის მოქმედება ველისად რჩება, QC მენეჯერის ოპერატორის როლით შესრულებული შეფასება კი ანონიმური.
🔐 მოქმედების როლი ცარიელი, უცნობი ან არავალიდურია (ძველი ჩანაწერი) → ველს **ანონიმური**, მომხმარებლის დღევანდელი
როლების მიუხედავად (Codex QA P1, 2026-12-24): დღევანდელი როლით ძველი მოქმედების როლი არ დგინდება — არც დასამალად,
არც გასახსნელად (მაგ. ყოფილი QC თანამშრომელი, რომელიც დღეს მხოლოდ ამზომველია). ბაზაში არაფერი იცვლება — მხოლოდ ჩვენება.
"""
from .. import domain as D

#: QC-ის როლები, რომელთა მოქმედებაც ველს სახელით ჩანს — მხოლოდ მოქმედების ცნობილი როლით (არა სახელით ან ID-ით).
NAMED_QC_ROLES = frozenset({D.QC_MANAGER})
#: სახელით ჩანს მხოლოდ ცნობილი არა-QC როლის მოქმედება (ამზომველი, საველე მენეჯერი, კოორდინატორი, სამსახურის უფროსი).
OPEN_ROLES = frozenset(D.ROLES) - frozenset(D.QC_ROLES)


def is_qc_actor(user, actor_role) -> bool:
    """ველისთვის დასამალი მოქმედებაა? QC როლი → კი; ცნობილი არა-QC როლი → არა; როლი ცარიელი / უცნობი /
    არავალიდური → კი (ავტორი არსებობს): მომხმარებლის დღევანდელი როლები **არ** გამოიყენება.
    🔐 ავტორის გარეშე (ძველი მოვლენა) + უცნობი / არავალიდური როლი (მაგ. „unknown“) → კი, ანონიმური (Codex QA,
    2026-12-24); ავტორი და როლი ორივე ცარიელი — სისტემის მოვლენა, დასამალი არაფერია."""
    if actor_role in D.QC_ROLES:
        return True
    if actor_role in OPEN_ROLES:
        return False
    return user is not None or bool(actor_role)


def named(viewer_role, actor_role) -> bool:
    """ველის მნახველი + QC მოქმედება, რომლის ავტორიც სახელით ჩანს (QC მენეჯერის ცნობილი როლი)."""
    return viewer_role in D.FIELD_ROLES and actor_role in NAMED_QC_ROLES


def hidden(viewer_role, user, actor_role) -> bool:
    return viewer_role in D.FIELD_ROLES and not named(viewer_role, actor_role) and is_qc_actor(user, actor_role)


def actor_name(viewer_role, user, actor_role) -> str:
    if hidden(viewer_role, user, actor_role):
        return D.QC_ANON_LABEL
    return user.full_name if user is not None else ""


def actor_label(viewer_role, user, actor_role) -> str:
    """სახელი იქ, სადაც როლი ცალკე არ იბეჭდება (ფოსტა, წერილი, პასუხების ისტორია): ველს QC მენეჯერი —
    „სახელი · QC მენეჯერი"; სხვა შემთხვევაში იგივე, რაც `actor_name`."""
    name = actor_name(viewer_role, user, actor_role)
    if name and user is not None and named(viewer_role, actor_role):
        return f"{name} · {D.ROLE_SHORT[actor_role]}"
    return name
