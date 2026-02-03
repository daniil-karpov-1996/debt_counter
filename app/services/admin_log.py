async def log_admin_action(
    db,
    admin_id: int,
    action: str,
    entity: str | None = None,
    entity_id: int | None = None,
    details: str | None = None,
):
    await db.execute(
        """
        INSERT INTO admin_logs(admin_id, action, entity, entity_id, details)
        VALUES(?,?,?,?,?)
        """,
        (admin_id, action, entity, entity_id, details)
    )

    # ВАЖНО:
    # если мы НЕ внутри транзакции — фиксируем лог сразу,
    # чтобы соединение не оставалось "в транзакции" и не ломало BEGIN в других местах
    try:
        in_tx = bool(getattr(db, "in_transaction", False))
    except Exception:
        in_tx = False

    if not in_tx:
        await db.commit()
