import tornado.web
from app.db import DB
from datetime import date
class BaseHandler(tornado.web.RequestHandler):
    @property
    def db(self):
        if not DB.conn:
            raise tornado.web.HTTPError(500, "DB not initialized")
        return DB.conn

    def get_current_user(self):
        return self.get_secure_cookie("admin_id")

    @property
    def current_admin_id(self):
        v = self.get_secure_cookie("admin_id")
        if not v:
            return None
        return int(v.decode("utf-8"))

    @property
    def is_superadmin(self) -> bool:
        return self.current_admin_id == 1

    def render(self, template_name, **kwargs):
        kwargs.setdefault("title", "Debt Admin")
        kwargs.setdefault("current_admin_id", self.current_admin_id)
        kwargs.setdefault("is_superadmin", self.is_superadmin)
        kwargs.setdefault("today", date.today().isoformat())
        super().render(template_name, **kwargs)


class AdminRequiredHandler(BaseHandler):
    def prepare(self):
        if not self.current_admin_id:
            self.redirect("/admin/login")
            self.finish()
