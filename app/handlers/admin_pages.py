from decimal import Decimal
import tornado.web

from app.handlers.base import BaseHandler, AdminRequiredHandler
from app.db import fetchone, fetchall
from app.auth import hash_password, verify_password
from app.services.allocation import apply_topup_fifo
from app.services.admin_log import log_admin_action
from app.services.excel import make_report_xlsx, make_person_report_xlsx

def _clamp_int(v, default: int, min_v: int, max_v: int) -> int:
    try:
        x = int(v)
    except Exception:
        return default
    return max(min_v, min(max_v, x))


def _sort_dir(v: str | None, default: str = "desc") -> str:
    if v and v.lower() in ("asc", "desc"):
        return v.lower()
    return default


def _pages(total: int, per_page: int) -> int:
    if per_page <= 0:
        return 1
    return max(1, (total + per_page - 1) // per_page)


def _order_by(sort_key: str | None, dir_: str, mapping: dict, default_key: str) -> str:
    col = mapping.get(sort_key or "", mapping[default_key])
    d = "ASC" if dir_ == "asc" else "DESC"
    return f"{col} {d}"


ALL_SELECT = """
SELECT
  i.id AS invoice_id,
  p.full_name AS person_name,
  c.name AS category_name,
  i.issued_at AS issued_at,
  i.amount AS amount,
  i.paid_amount AS paid_amount,
  (i.amount - i.paid_amount) AS remaining,
  i.unit_price AS unit_price,
  i.quantity AS quantity,
  i.extra_services AS extra_services,
  i.cashback5 AS cashback5,
  i.description AS description
FROM invoices i
JOIN people p ON p.id = i.person_id
JOIN categories c ON c.id = i.category_id
WHERE 1=1
"""

# =========================
# AUTH
# =========================

class LoginHandler(BaseHandler):
    async def get(self):
        row = await fetchone(self.db, "SELECT COUNT(*) AS c FROM admin_users", ())
        has_admin = int(row["c"]) > 0 if row else False
        self.render("login.html", error=None, has_admin=has_admin, title="Вход")

    async def post(self):
        username = self.get_body_argument("username", "").strip()
        password = self.get_body_argument("password", "")

        row = await fetchone(
            self.db,
            "SELECT id, password_hash, is_active FROM admin_users WHERE username=?",
            (username,)
        )

        if not row or int(row["is_active"]) != 1:
            return self.render("login.html", error="Неверный логин или пароль", has_admin=True)

        if not verify_password(password, row["password_hash"]):
            return self.render("login.html", error="Неверный логин или пароль", has_admin=True)

        self.set_secure_cookie("admin_id", str(int(row["id"])))

        await log_admin_action(
            self.db,
            admin_id=int(row["id"]),
            action="login"
        )

        self.redirect("/admin")


class BootstrapAdminHandler(BaseHandler):
    async def post(self):
        row = await fetchone(self.db, "SELECT COUNT(*) AS c FROM admin_users", ())
        if row and int(row["c"]) > 0:
            raise tornado.web.HTTPError(409)

        username = self.get_body_argument("username")
        password = self.get_body_argument("password")

        ph = hash_password(password)
        await self.db.execute(
            "INSERT INTO admin_users(username, password_hash, is_active) VALUES(?,?,1)",
            (username, ph)
        )
        await self.db.commit()

        self.redirect("/admin/login")


class LogoutHandler(BaseHandler):
    async def get(self):
        if self.current_admin_id:
            await log_admin_action(
                self.db,
                admin_id=self.current_admin_id,
                action="logout"
            )
        self.clear_cookie("admin_id")
        self.redirect("/admin/login")


# =========================
# DASHBOARD
# =========================

class DashboardHandler(AdminRequiredHandler):
    @tornado.web.authenticated
    async def get(self):
        self.render("dashboard.html", title="Дашборд")


# =========================
# PEOPLE
# =========================

class PeopleHandler(AdminRequiredHandler):
    @tornado.web.authenticated
    async def get(self):
        page = _clamp_int(self.get_argument("page", "1"), 1, 1, 10_000)
        per_page = _clamp_int(self.get_argument("per_page", "50"), 50, 10, 200)
        sort = self.get_argument("sort", "created")
        dir_ = _sort_dir(self.get_argument("dir", "desc"), default="desc")

        # sort whitelist
        sort_map = {
            "id": "p.id",
            "name": "p.full_name",
            "created": "p.created_at",
            "balance": "balance_value",
            "credit": "p.credit_balance",
            "debt": "total_debt",
        }
        order_by = _order_by(sort, dir_, sort_map, default_key="created")

        # total count
        row = await fetchone(self.db, "SELECT COUNT(*) AS c FROM people", ())
        total = int(row["c"]) if row else 0
        pages = _pages(total, per_page)
        if page > pages:
            page = pages
        offset = (page - 1) * per_page

        # people list with debt aggregation + computed "balance_value"
        people = await fetchall(
            self.db,
            f"""
            SELECT
              p.id,
              p.full_name,
              p.phone,
              p.created_at,
              p.credit_balance,
              COALESCE(SUM(
                CASE
                  WHEN i.amount > i.paid_amount
                  THEN (i.amount - i.paid_amount)
                  ELSE 0
                END
              ), 0) AS total_debt,
              CASE
                WHEN p.credit_balance > 0 THEN p.credit_balance
                ELSE -COALESCE(SUM(
                  CASE
                    WHEN i.amount > i.paid_amount
                    THEN (i.amount - i.paid_amount)
                    ELSE 0
                  END
                ), 0)
              END AS balance_value
            FROM people p
            LEFT JOIN invoices i ON i.person_id = p.id
            GROUP BY p.id
            ORDER BY {order_by}
            LIMIT ? OFFSET ?
            """,
            (per_page, offset)
        )

        self.render(
            "people.html",
            people=[dict(p) for p in people],
            error=None,
            page=page,
            pages=pages,
            per_page=per_page,
            sort=sort,
            dir=dir_,
            title="Люди"
        )


    @tornado.web.authenticated
    async def post(self):
        full_name = self.get_body_argument("full_name").strip()
        phone = self.get_body_argument("phone", "").strip() or None

        await self.db.execute(
            "INSERT INTO people(full_name, phone) VALUES(?,?)",
            (full_name, phone)
        )
        await self.db.commit()

        await log_admin_action(
            self.db,
            admin_id=self.current_admin_id,
            action="create_person",
            entity="person",
            details=full_name
        )

        self.redirect("/admin/people")


# =========================
# CATEGORIES
# =========================

class CategoriesHandler(AdminRequiredHandler):
    @tornado.web.authenticated
    async def get(self):
        cats = await fetchall(self.db, "SELECT * FROM categories ORDER BY id DESC", ())
        self.render("categories.html", categories=[dict(c) for c in cats], error=None)

    @tornado.web.authenticated
    async def post(self):
        name = self.get_body_argument("name").strip()

        await self.db.execute(
            "INSERT INTO categories(name) VALUES(?)",
            (name,)
        )
        await self.db.commit()

        await log_admin_action(
            self.db,
            admin_id=self.current_admin_id,
            action="create_category",
            entity="category",
            details=name
        )

        self.redirect("/admin/categories")


# =========================
# INVOICES (СЧЕТА)
# =========================

class InvoicesHandler(AdminRequiredHandler):
    @tornado.web.authenticated
    async def get(self):
        page = _clamp_int(self.get_argument("page", "1"), 1, 1, 100_000)
        per_page = _clamp_int(self.get_argument("per_page", "200"), 200, 50, 500)
        sort = self.get_argument("sort", "date")
        dir_ = _sort_dir(self.get_argument("dir", "desc"), default="desc")

        sort_map = {
            "id": "i.id",
            "date": "i.issued_at",
            "person": "p.full_name",
            "category": "c.name",
            "amount": "i.amount",
            "paid": "i.paid_amount",
            "remaining": "(i.amount - i.paid_amount)",
        }
        order_by = _order_by(sort, dir_, sort_map, default_key="date")

        row = await fetchone(self.db, "SELECT COUNT(*) AS c FROM invoices", ())
        total = int(row["c"]) if row else 0
        pages = _pages(total, per_page)
        if page > pages:
            page = pages
        offset = (page - 1) * per_page

        people = await fetchall(self.db, "SELECT id, full_name FROM people ORDER BY full_name", ())
        cats = await fetchall(self.db, "SELECT id, name FROM categories ORDER BY name", ())

        invoices = await fetchall(
            self.db,
            f"""
            SELECT
              i.id AS invoice_id,
              p.full_name AS person_name,
              c.name AS category_name,
              i.issued_at,
              i.amount,
              i.paid_amount,
              (i.amount - i.paid_amount) AS remaining,
              i.unit_price,
              i.quantity,
              i.extra_services,
              i.cashback5,
              i.description
            FROM invoices i
            JOIN people p ON p.id = i.person_id
            JOIN categories c ON c.id = i.category_id
            ORDER BY {order_by}
            LIMIT ? OFFSET ?
            """,
            (per_page, offset)
        )

        self.render(
            "invoices.html",
            people=[dict(p) for p in people],
            categories=[dict(c) for c in cats],
            invoices=[dict(i) for i in invoices],
            error=None,
            page=page,
            pages=pages,
            per_page=per_page,
            sort=sort,
            dir=dir_,
            title="Счета"
        )


    @tornado.web.authenticated
    async def post(self):
        person_id = int(self.get_body_argument("person_id"))
        category_id = int(self.get_body_argument("category_id"))

        unit_price = float(self.get_body_argument("unit_price"))
        quantity = float(self.get_body_argument("quantity"))
        extra_services = float(self.get_body_argument("extra_services", "0") or 0)
        cashback5 = 1 if self.get_body_argument("cashback5", "") == "on" else 0
        description = self.get_body_argument("description", "").strip() or None

        base = unit_price * quantity
        if cashback5:
            base *= 0.95
        total = base + extra_services
        
        issued_at = self.get_body_argument("issued_at", "").strip()
        if not issued_at:
            issued_at = None

        
        # НИКАКОГО BEGIN IMMEDIATE
        try:
            await self.db.execute(
                """
                INSERT INTO invoices
                (person_id, category_id, issued_at, amount, description,
                 unit_price, quantity, extra_services, cashback5)
                VALUES (?,?,?,?,?,?,?,?,?)
                """,
                (
                    person_id,
                    category_id,
                    issued_at,      # ← ВАЖНО
                    float(total),
                    description,
                    unit_price,
                    quantity,
                    extra_services,
                    cashback5
                )
            )


            # авто-погашение авансом
            row = await fetchone(self.db, "SELECT credit_balance FROM people WHERE id=?", (person_id,))
            credit = float(row["credit_balance"]) if row else 0.0

            if credit > 0:
                unpaid = await fetchall(
                    self.db,
                    """
                    SELECT id, amount, paid_amount
                    FROM invoices
                    WHERE person_id=? AND amount > paid_amount
                    ORDER BY issued_at ASC, id ASC
                    """,
                    (person_id,)
                )

                for inv in unpaid:
                    if credit <= 0:
                        break
                    remaining = float(inv["amount"]) - float(inv["paid_amount"])
                    if remaining <= 0:
                        continue
                    pay = min(credit, remaining)
                    await self.db.execute(
                        "UPDATE invoices SET paid_amount = paid_amount + ? WHERE id=?",
                        (pay, inv["id"])
                    )
                    credit -= pay

                await self.db.execute(
                    "UPDATE people SET credit_balance=? WHERE id=?",
                    (credit, person_id)
                )

            # лог ПОСЛЕ бизнес-логики
            await log_admin_action(
                self.db,
                admin_id=self.current_admin_id,
                action="create_invoice",
                entity="invoice",
                details=f"person_id={person_id}, amount={total}"
            )

            await self.db.commit()

        except Exception:
            await self.db.rollback()
            raise


        self.redirect("/admin/invoices")


# =========================
# TOPUP (ПОПОЛНЕНИЕ)
# =========================

class TopUpPageHandler(AdminRequiredHandler):
    @tornado.web.authenticated
    async def get(self):
        people = await fetchall(
            self.db,
            """
            SELECT
              p.id,
              p.full_name,
              p.credit_balance,
              COALESCE(SUM(
                CASE WHEN i.amount > i.paid_amount
                THEN (i.amount - i.paid_amount) ELSE 0 END
              ),0) AS total_debt
            FROM people p
            LEFT JOIN invoices i ON i.person_id = p.id
            GROUP BY p.id
            ORDER BY p.full_name
            """
        )
        self.render("topup.html", people=[dict(p) for p in people], result=None, error=None)

    @tornado.web.authenticated
    async def post(self):
        person_id = int(self.get_body_argument("person_id"))
        amount = Decimal(self.get_body_argument("amount"))
        note = self.get_body_argument("note", "").strip() or None
        created_at = self.get_body_argument("created_at", "").strip()
        if not created_at:
            created_at = None
        await apply_topup_fifo(
            self.db,
            person_id=person_id,
            admin_id=self.current_admin_id,
            amount=amount,
            note=note,
            created_at=created_at
        )

        await log_admin_action(
            self.db,
            admin_id=self.current_admin_id,
            action="topup",
            entity="person",
            entity_id=person_id,
            details=f"amount={amount}"
        )

        self.redirect("/admin/topup")


# =========================
# REPORTS
# =========================

class ReportPersonPageHandler(AdminRequiredHandler):
    @tornado.web.authenticated
    async def get(self):
        people = await fetchall(self.db, "SELECT id, full_name FROM people ORDER BY full_name", ())
        person_id = self.get_argument("person_id", None)

        page = _clamp_int(self.get_argument("page", "1"), 1, 1, 100_000)
        per_page = _clamp_int(self.get_argument("per_page", "200"), 200, 50, 500)
        sort = self.get_argument("sort", "date")
        dir_ = _sort_dir(self.get_argument("dir", "desc"), default="desc")

        sort_map = {
            "id": "i.id",
            "date": "i.issued_at",
            "category": "c.name",
            "amount": "i.amount",
            "paid": "i.paid_amount",
            "remaining": "(i.amount - i.paid_amount)",
        }
        order_by = _order_by(sort, dir_, sort_map, default_key="date")

        items = []
        payments = []
        total_unpaid = 0.0
        person_name = None
        pages = 1

        if person_id:
            pid = int(person_id)

            pr = await fetchone(self.db, "SELECT full_name FROM people WHERE id=?", (pid,))
            person_name = pr["full_name"] if pr else None

            # count invoices for person
            cnt = await fetchone(self.db, "SELECT COUNT(*) AS c FROM invoices WHERE person_id=?", (pid,))
            total = int(cnt["c"]) if cnt else 0
            pages = _pages(total, per_page)
            if page > pages:
                page = pages
            offset = (page - 1) * per_page

            # paged invoices
            rows = await fetchall(
                self.db,
                f"""
                {ALL_SELECT}
                AND i.person_id=?
                ORDER BY {order_by}
                LIMIT ? OFFSET ?
                """,
                (pid, per_page, offset)
            )
            items = [dict(r) for r in rows]

            # unpaid sum (total)
            t = await fetchone(
                self.db,
                "SELECT COALESCE(SUM(amount - paid_amount),0) AS total FROM invoices WHERE person_id=? AND amount>paid_amount",
                (pid,)
            )
            total_unpaid = float(t["total"]) if t else 0.0

            # payments (без пагинации обычно их меньше; если надо — скажи, сделаем тоже постранично)
            pay_rows = await fetchall(
                self.db,
                """
                SELECT
                  pay.id AS payment_id,
                  pay.amount AS amount,
                  pay.note AS note,
                  pay.created_at AS created_at,
                  au.username AS admin_username
                FROM payments pay
                LEFT JOIN admin_users au ON au.id = pay.admin_id
                WHERE pay.person_id=?
                ORDER BY pay.created_at DESC, pay.id DESC
                """,
                (pid,)
            )
            payments = [dict(p) for p in pay_rows]

        self.render(
            "report_person.html",
            people=[dict(p) for p in people],
            person_id=person_id,
            person_name=person_name,
            items=items,
            payments=payments,
            total=total_unpaid,
            page=page,
            pages=pages,
            per_page=per_page,
            sort=sort,
            dir=dir_,
            title="Отчет по человеку"
        )



class ReportCategoryPageHandler(AdminRequiredHandler):
    @tornado.web.authenticated
    async def get(self):
        cats = await fetchall(self.db, "SELECT id, name FROM categories ORDER BY name", ())
        category_id = self.get_argument("category_id", None)

        page = _clamp_int(self.get_argument("page", "1"), 1, 1, 100_000)
        per_page = _clamp_int(self.get_argument("per_page", "200"), 200, 50, 500)
        sort = self.get_argument("sort", "date")
        dir_ = _sort_dir(self.get_argument("dir", "desc"), default="desc")

        sort_map = {
            "id": "i.id",
            "date": "i.issued_at",
            "person": "p.full_name",
            "amount": "i.amount",
            "paid": "i.paid_amount",
            "remaining": "(i.amount - i.paid_amount)",
        }
        order_by = _order_by(sort, dir_, sort_map, default_key="date")

        items = []
        total_unpaid = 0.0
        pages = 1

        if category_id:
            cid = int(category_id)

            cnt = await fetchone(self.db, "SELECT COUNT(*) AS c FROM invoices WHERE category_id=?", (cid,))
            total = int(cnt["c"]) if cnt else 0
            pages = _pages(total, per_page)
            if page > pages:
                page = pages
            offset = (page - 1) * per_page

            rows = await fetchall(
                self.db,
                f"""
                {ALL_SELECT}
                AND i.category_id=?
                ORDER BY {order_by}
                LIMIT ? OFFSET ?
                """,
                (cid, per_page, offset)
            )
            items = [dict(r) for r in rows]

            t = await fetchone(
                self.db,
                "SELECT COALESCE(SUM(amount - paid_amount),0) AS total FROM invoices WHERE category_id=? AND amount>paid_amount",
                (cid,)
            )
            total_unpaid = float(t["total"]) if t else 0.0

        self.render(
            "report_category.html",
            categories=[dict(c) for c in cats],
            category_id=category_id,
            items=items,
            total=total_unpaid,
            page=page,
            pages=pages,
            per_page=per_page,
            sort=sort,
            dir=dir_,
            title="Отчет по категории"
        )



class ReportPersonXlsxHandler(AdminRequiredHandler):
    @tornado.web.authenticated
    async def get(self, person_id: str):
        # счета
        inv_rows = await fetchall(
            self.db,
            ALL_SELECT + " AND i.person_id=? ORDER BY i.issued_at DESC, i.id DESC",
            (int(person_id),)
        )
        invoices = [dict(r) for r in inv_rows]

        # пополнения
        pay_rows = await fetchall(
            self.db,
            """
            SELECT
              pay.id AS payment_id,
              pay.amount AS amount,
              pay.note AS note,
              pay.created_at AS created_at,
              au.username AS admin_username
            FROM payments pay
            LEFT JOIN admin_users au ON au.id = pay.admin_id
            WHERE pay.person_id=?
            ORDER BY pay.created_at DESC, pay.id DESC
            """,
            (int(person_id),)
        )
        payments = [dict(r) for r in pay_rows]

        # имя человека для заголовка
        pr = await fetchone(self.db, "SELECT full_name FROM people WHERE id=?", (int(person_id),))
        person_name = pr["full_name"] if pr else f"ID {person_id}"

        x = make_person_report_xlsx(person_name=person_name, invoices=invoices, payments=payments)

        self.set_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.set_header("Content-Disposition", f'attachment; filename="otchet_chelovek_{person_id}.xlsx"')
        self.finish(x)


class ReportCategoryXlsxHandler(AdminRequiredHandler):
    @tornado.web.authenticated
    async def get(self, category_id: str):
        rows = await fetchall(
            self.db,
            ALL_SELECT + " AND i.category_id=? ORDER BY i.issued_at DESC, i.id DESC",
            (int(category_id),)
        )
        x = make_report_xlsx([dict(r) for r in rows])
        self.set_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.set_header("Content-Disposition", f'attachment; filename="otchet_kategoriya_{category_id}.xlsx"')
        self.finish(x)


class AdminProfileHandler(AdminRequiredHandler):
    async def get(self):
        admin = await fetchone(
            self.db,
            "SELECT id, username FROM admin_users WHERE id=?",
            (self.current_admin_id,)
        )
        self.render("admin_profile.html", admin=dict(admin), error=None, title="Профиль")

    async def post(self):
        username = self.get_body_argument("username").strip()
        password = self.get_body_argument("password", "").strip()

        if not username:
            return self.render(
                "admin_profile.html",
                admin={"id": self.current_admin_id, "username": username},
                error="Имя не может быть пустым",
                title="Профиль"
            )

        await self.db.execute(
            "UPDATE admin_users SET username=? WHERE id=?",
            (username, self.current_admin_id)
        )

        if password:
            from app.auth import hash_password
            await self.db.execute(
                "UPDATE admin_users SET password_hash=? WHERE id=?",
                (hash_password(password), self.current_admin_id)
            )

        await self.db.commit()
        self.redirect("/admin/profile")


class AdminUsersHandler(AdminRequiredHandler):
    async def get(self):
        if not self.is_superadmin:
            raise tornado.web.HTTPError(403)

        admins = await fetchall(
            self.db,
            "SELECT id, username, is_active FROM admin_users ORDER BY id"
        )
        self.render(
            "admin_users.html",
            admins=[dict(a) for a in admins],
            error=None,
            title="Админы"
        )

    async def post(self):
        if not self.is_superadmin:
            raise tornado.web.HTTPError(403)

        username = self.get_body_argument("username").strip()
        password = self.get_body_argument("password").strip()

        if not username or not password:
            admins = await fetchall(self.db, "SELECT id, username, is_active FROM admin_users")
            return self.render(
                "admin_users.html",
                admins=[dict(a) for a in admins],
                error="Имя и пароль обязательны",
                title="Админы"
            )

        from app.auth import hash_password
        await self.db.execute(
            "INSERT INTO admin_users(username, password_hash, is_active) VALUES(?,?,1)",
            (username, hash_password(password))
        )
        await self.db.commit()
        self.redirect("/admin/admins")


class AdminEditHandler(AdminRequiredHandler):
    async def get(self, admin_id: str):
        if not self.is_superadmin:
            raise tornado.web.HTTPError(403)

        admin = await fetchone(
            self.db,
            "SELECT id, username, is_active FROM admin_users WHERE id=?",
            (int(admin_id),)
        )
        self.render("admin_edit.html", admin=dict(admin), error=None, title="Редактирование админа")

    async def post(self, admin_id: str):
        if not self.is_superadmin:
            raise tornado.web.HTTPError(403)

        username = self.get_body_argument("username").strip()
        password = self.get_body_argument("password", "").strip()
        is_active = int(self.get_body_argument("is_active", "1"))

        await self.db.execute(
            "UPDATE admin_users SET username=?, is_active=? WHERE id=?",
            (username, is_active, int(admin_id))
        )

        if password:
            from app.auth import hash_password
            await self.db.execute(
                "UPDATE admin_users SET password_hash=? WHERE id=?",
                (hash_password(password), int(admin_id))
            )

        await self.db.commit()
        self.redirect("/admin/admins")


class AdminLogsHandler(AdminRequiredHandler):
    async def get(self):
        if not self.is_superadmin:
            raise tornado.web.HTTPError(403)

        page = int(self.get_argument("page", 1))
        if page < 1:
            page = 1

        limit = 200
        offset = (page - 1) * limit

        logs = await fetchall(
            self.db,
            """
            SELECT
              l.id,
              l.created_at,
              l.action,
              l.entity,
              l.entity_id,
              l.details,
              a.username
            FROM admin_logs l
            LEFT JOIN admin_users a ON a.id = l.admin_id
            ORDER BY l.id DESC
            LIMIT ? OFFSET ?
            """,
            (limit, offset)
        )

        cnt = await fetchone(self.db, "SELECT COUNT(*) AS c FROM admin_logs", ())
        total = int(cnt["c"])
        pages = (total + limit - 1) // limit

        self.render(
            "admin_logs.html",
            logs=[dict(l) for l in logs],
            page=page,
            pages=pages,
            title="Логи админов"
        )


class PersonEditHandler(AdminRequiredHandler):
    @tornado.web.authenticated
    async def get(self, person_id: str):
        person = await fetchone(
            self.db,
            """
            SELECT
              id,
              full_name,
              phone,
              created_at
            FROM people
            WHERE id=?
            """,
            (int(person_id),)
        )

        if not person:
            raise tornado.web.HTTPError(404)

        self.render(
            "person_edit.html",
            person=dict(person),
            error=None,
            title="Редактирование клиента"
        )

    @tornado.web.authenticated
    async def post(self, person_id: str):
        full_name = self.get_body_argument("full_name").strip()
        phone = self.get_body_argument("phone", "").strip() or None

        if not full_name:
            person = await fetchone(
                self.db,
                "SELECT id, full_name, phone FROM people WHERE id=?",
                (int(person_id),)
            )
            return self.render(
                "person_edit.html",
                person=dict(person),
                error="Имя не может быть пустым",
                title="Редактирование клиента"
            )

        await self.db.execute(
            """
            UPDATE people
            SET full_name=?, phone=?
            WHERE id=?
            """,
            (full_name, phone, int(person_id))
        )
        await self.db.commit()

        # лог действия
        await log_admin_action(
            self.db,
            admin_id=self.current_admin_id,
            action="edit_person",
            entity="person",
            entity_id=int(person_id),
            details=f"full_name={full_name}"
        )

        self.redirect("/admin/people")


class CategoryEditHandler(AdminRequiredHandler):
    @tornado.web.authenticated
    async def get(self, category_id: str):
        category = await fetchone(
            self.db,
            """
            SELECT id, name, created_at
            FROM categories
            WHERE id=?
            """,
            (int(category_id),)
        )

        if not category:
            raise tornado.web.HTTPError(404)

        self.render(
            "category_edit.html",
            category=dict(category),
            error=None,
            title="Редактирование категории"
        )

    @tornado.web.authenticated
    async def post(self, category_id: str):
        name = self.get_body_argument("name").strip()

        if not name:
            category = await fetchone(
                self.db,
                "SELECT id, name FROM categories WHERE id=?",
                (int(category_id),)
            )
            return self.render(
                "category_edit.html",
                category=dict(category),
                error="Название не может быть пустым",
                title="Редактирование категории"
            )

        await self.db.execute(
            """
            UPDATE categories
            SET name=?
            WHERE id=?
            """,
            (name, int(category_id))
        )
        await self.db.commit()

        await log_admin_action(
            self.db,
            admin_id=self.current_admin_id,
            action="edit_category",
            entity="category",
            entity_id=int(category_id),
            details=f"name={name}"
        )

        self.redirect("/admin/categories")


class InvoiceDeleteHandler(AdminRequiredHandler):
    @tornado.web.authenticated
    async def post(self, invoice_id: str):
        iid = int(invoice_id)

        try:
            inv = await fetchone(
                self.db,
                "SELECT person_id, paid_amount FROM invoices WHERE id=?",
                (iid,)
            )
            if not inv:
                raise tornado.web.HTTPError(404)

            person_id = inv["person_id"]
            paid = float(inv["paid_amount"])

            # вернуть аванс
            if paid > 0:
                await self.db.execute(
                    "UPDATE people SET credit_balance = credit_balance + ? WHERE id=?",
                    (paid, person_id)
                )

            # удалить счёт
            await self.db.execute("DELETE FROM invoices WHERE id=?", (iid,))
            await self.db.commit()

            await log_admin_action(
                self.db,
                admin_id=self.current_admin_id,
                action="delete_invoice",
                entity="invoice",
                entity_id=iid,
                details=f"refund={paid}"
            )

        except Exception:
            await self.db.rollback()
            raise

        self.redirect("/admin/invoices")


class InvoiceEditHandler(AdminRequiredHandler):
    @tornado.web.authenticated
    async def get(self, invoice_id: str):
        inv = await fetchone(
            self.db,
            """
            SELECT i.*, p.full_name
            FROM invoices i
            JOIN people p ON p.id = i.person_id
            WHERE i.id=?
            """,
            (int(invoice_id),)
        )
        if not inv:
            raise tornado.web.HTTPError(404)

        self.render(
            "invoice_edit.html",
            invoice=dict(inv),
            title="Редактирование счёта"
        )

    @tornado.web.authenticated
    async def post(self, invoice_id: str):
        iid = int(invoice_id)

        inv = await fetchone(self.db, "SELECT * FROM invoices WHERE id=?", (iid,))
        if not inv:
            raise tornado.web.HTTPError(404)

        person_id = inv["person_id"]
        old_paid = float(inv["paid_amount"])

        unit_price = float(self.get_body_argument("unit_price"))
        quantity = float(self.get_body_argument("quantity"))
        extra = float(self.get_body_argument("extra_services", "0") or 0)
        cashback5 = 1 if self.get_body_argument("cashback5", "") == "on" else 0
        desc = self.get_body_argument("description", "").strip() or None

        base = unit_price * quantity
        if cashback5:
            base *= 0.95
        new_amount = base + extra
        issued_at = self.get_body_argument("issued_at").strip()
        try:
            # 1. вернуть аванс
            if old_paid > 0:
                await self.db.execute(
                    "UPDATE people SET credit_balance = credit_balance + ? WHERE id=?",
                    (old_paid, person_id)
                )

            # 2. обновить счёт
            issued_at = self.get_body_argument("issued_at", "").strip()
            if not issued_at:
                issued_at = None
            await self.db.execute(
                """
                UPDATE invoices
                SET
                  issued_at=?,
                  amount=?,
                  paid_amount=0,
                  unit_price=?,
                  quantity=?,
                  extra_services=?,
                  cashback5=?,
                  description=?
                WHERE id=?
                """,
                (
                    issued_at,
                    new_amount,
                    unit_price,
                    quantity,
                    extra,
                    cashback5,
                    desc,
                    iid
                )
            )


            # 3. заново применить аванс FIFO
            # перераспределяем текущий аванс вручную (FIFO)
            row = await fetchone(
                self.db,
                "SELECT credit_balance FROM people WHERE id=?",
                (person_id,)
            )
            credit = float(row["credit_balance"]) if row else 0.0

            if credit > 0:
                invoices = await fetchall(
                    self.db,
                    """
                    SELECT id, amount, paid_amount
                    FROM invoices
                    WHERE person_id=?
                    ORDER BY issued_at ASC, id ASC
                    """,
                    (person_id,)
                )

                for inv2 in invoices:
                    if credit <= 0:
                        break

                    remaining = float(inv2["amount"]) - float(inv2["paid_amount"])
                    if remaining <= 0:
                        continue

                    pay = min(credit, remaining)

                    await self.db.execute(
                        "UPDATE invoices SET paid_amount = paid_amount + ? WHERE id=?",
                        (pay, inv2["id"])
                    )

                    credit -= pay

                await self.db.execute(
                    "UPDATE people SET credit_balance=? WHERE id=?",
                    (credit, person_id)
                )


            await self.db.commit()

            await log_admin_action(
                self.db,
                admin_id=self.current_admin_id,
                action="edit_invoice",
                entity="invoice",
                entity_id=iid,
                details=f"new_amount={new_amount}"
            )

        except Exception:
            await self.db.rollback()
            raise

        self.redirect("/admin/invoices")
