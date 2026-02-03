from decimal import Decimal
from app.db import fetchone, fetchall


async def apply_topup_fifo(
    conn,
    *,
    person_id: int,
    admin_id: int,
    amount: Decimal,
    note: str | None,
    created_at: str | None = None,   # ← НОВОЕ: дата пополнения
):
    # 1. Получаем человека
    person = await fetchone(
        conn,
        "SELECT id, credit_balance FROM people WHERE id=?",
        (person_id,)
    )
    if not person:
        raise ValueError("person not found")

    # 2. Создаём запись о пополнении
    # Если created_at = None → SQLite подставит datetime('now')
    cur = await conn.execute(
        """
        INSERT INTO payments (person_id, admin_id, amount, note, created_at)
        VALUES (?,?,?,?,?)
        """,
        (
            person_id,
            admin_id,
            float(amount),
            note,
            created_at
        )
    )
    payment_id = cur.lastrowid

    # 3. Сколько денег доступно для распределения
    available = Decimal(str(amount)) + Decimal(str(person["credit_balance"]))
    allocated_total = Decimal("0")

    # 4. Берём неоплаченные счета в FIFO-порядке
    invoices = await fetchall(
        conn,
        """
        SELECT id, amount, paid_amount
        FROM invoices
        WHERE person_id=? AND amount > paid_amount
        ORDER BY issued_at ASC, id ASC
        """,
        (person_id,)
    )

    # 5. Распределяем деньги по счетам
    for inv in invoices:
        if available <= 0:
            break

        inv_id = int(inv["id"])
        remaining = Decimal(str(inv["amount"])) - Decimal(str(inv["paid_amount"]))

        if remaining <= 0:
            continue

        to_pay = remaining if remaining <= available else available
        if to_pay <= 0:
            continue

        # Обновляем счёт
        await conn.execute(
            "UPDATE invoices SET paid_amount = paid_amount + ? WHERE id=?",
            (float(to_pay), inv_id)
        )

        # Фиксируем аллокацию (для аудита)
        await conn.execute(
            """
            INSERT INTO invoice_allocations (payment_id, invoice_id, amount)
            VALUES (?,?,?)
            ON CONFLICT(payment_id, invoice_id)
            DO UPDATE SET amount = amount + excluded.amount
            """,
            (payment_id, inv_id, float(to_pay))
        )

        available -= to_pay
        allocated_total += to_pay

    # 6. Обновляем аванс человека
    await conn.execute(
        "UPDATE people SET credit_balance=? WHERE id=?",
        (float(available), person_id)
    )

    # 7. Возвращаем результат (можно использовать в логике / логах)
    return {
        "payment_id": payment_id,
        "allocated_total": float(allocated_total),
        "new_credit_balance": float(available),
    }
