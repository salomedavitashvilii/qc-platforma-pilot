# -*- coding: utf-8 -*-
"""
T-072 FIX1 (P2-4): ოქმის საერთო საკეტის კონტრაქტი ღია მოთხოვნის შემქმნელებსა და ადმინის „ეტაპზე დაბრუნებას“ შორის.

  • ყველა მხარე ჯერ იღებს ოქმის მწკრივის საკეტს — `lock()` = `SELECT … FOR UPDATE` (ტრანზაქციის ბოლომდე), მერე კითხულობს
    guard-ებს / ისტორიას და წერს. PostgreSQL-ზე ერთი მეორეს ელოდება: დაბრუნება ან ხედავს ღია მოთხოვნას, ან მოთხოვნა
    იქმნება უკვე დაბრუნებულ ოქმზე. SQLite-ზე ჩაწერა ისედაც სერიულია (FOR UPDATE იგნორდება).
  • ღია მოთხოვნა ოქმს არ ცვლის, ამიტომ ვერსია არ იზრდება (არსებული სემანტიკა: სხვისი ღია ფორმა არ მოძველდება).
  • სტატუსის შეცვლის მოთხოვნა (workflow.apply) ოქმის მწკრივს უკვე ბლოკავს ვერსიის CAS-ით (_bump_version).
  • FIX2 P2-2 (Codex NO-GO 24eb694): მოთხოვნის შემქმნელი საკეტს იღებს **პირველად** (`lock_item`) და ოქმს თავიდან კითხულობს —
    უფლება (operator_id), ბოლო ხილული გადაწყვეტილება და guard-ები მოწმდება საკეტის ქვეშ. ასე დაბრუნება, რომელმაც
    საკეტი ადრე აიღო, ძველ მფლობელს / დამალულ გადაწყვეტილებას მოთხოვნას ვეღარ შეაქმნევინებს.
"""
from sqlalchemy import select

from ..models import QcItem


def lock(db, item_id):
    """ოქმის მწკრივის საკეტი; აბრუნებს მიმდინარე ვერსიას (None — ოქმი არ არის)."""
    return db.execute(select(QcItem.version).where(QcItem.id == item_id).with_for_update()).scalar_one_or_none()


def lock_item(db, item_id):
    """FIX2 P2-2: ოქმის მწკრივის საკეტი + ოქმი თავიდან (populate_existing — სესიაში არსებული ობიექტიც განახლდება).
    None — ოქმი არ არის."""
    return db.execute(select(QcItem).where(QcItem.id == item_id).with_for_update()
                      .execution_options(populate_existing=True)).scalar_one_or_none()
