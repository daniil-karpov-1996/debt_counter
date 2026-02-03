import os
import tornado.ioloop
import tornado.web
from dotenv import load_dotenv
load_dotenv()
from app.db import DB
from app.settings import APP_PORT, COOKIE_SECRET

from app.handlers.admin_pages import (
    LoginHandler, BootstrapAdminHandler, LogoutHandler,
    DashboardHandler, PeopleHandler, CategoriesHandler,
    InvoicesHandler, TopUpPageHandler,
    ReportPersonPageHandler, ReportCategoryPageHandler,
    ReportPersonXlsxHandler, ReportCategoryXlsxHandler,
	AdminProfileHandler, AdminUsersHandler,
	AdminEditHandler, AdminLogsHandler,
	PersonEditHandler, CategoryEditHandler,
	InvoiceDeleteHandler, InvoiceEditHandler
)

def make_app():
    settings = dict(
        debug=True,
        template_path=os.path.join(os.path.dirname(__file__), "..", "templates"),
        cookie_secret=COOKIE_SECRET,
        login_url="/admin/login",
        xsrf_cookies=False,  # для простоты. Для прода лучше включить.
    )
    return tornado.web.Application([
        (r"/admin/login", LoginHandler),
        (r"/admin/bootstrap", BootstrapAdminHandler),
        (r"/admin/logout", LogoutHandler),

        (r"/admin", DashboardHandler),
        (r"/admin/people", PeopleHandler),
        (r"/admin/categories", CategoriesHandler),
		(r"/admin/categories/([0-9]+)", CategoryEditHandler),
        (r"/admin/invoices", InvoicesHandler),
		(r"/admin/invoices/delete/([0-9]+)", InvoiceDeleteHandler),
		(r"/admin/invoices/edit/([0-9]+)", InvoiceEditHandler),
        (r"/admin/topup", TopUpPageHandler),

        (r"/admin/report/person", ReportPersonPageHandler),
        (r"/admin/report/category", ReportCategoryPageHandler),
        (r"/admin/profile", AdminProfileHandler),
        (r"/admin/admins", AdminUsersHandler),
		(r"/admin/people/([0-9]+)", PersonEditHandler),
        (r"/admin/admins/([0-9]+)", AdminEditHandler),
		(r"/admin/logs", AdminLogsHandler),
        (r"/admin/report/person/([0-9]+)\.xlsx", ReportPersonXlsxHandler),
        (r"/admin/report/category/([0-9]+)\.xlsx", ReportCategoryXlsxHandler),
    ], **settings)

async def main():
    await DB.init()
    app = make_app()
    app.listen(APP_PORT)
    print(f"Listening on http://127.0.0.1:{APP_PORT}/admin")

if __name__ == "__main__":
    tornado.ioloop.IOLoop.current().run_sync(main)
    tornado.ioloop.IOLoop.current().start()
