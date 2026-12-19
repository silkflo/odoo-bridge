"""HR in the allowlist, exactly STYD's API-key HR read:
the same models, the same field lists, the same fields left out. Read over the
outbound channel only, as the asking member's own Odoo user (no sudo, read-only
cursor); the sudo HTTP routes refuse it."""

import uuid

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from odoo.addons.styd_odoo_bridge.models import bridge_channel_executor as ex
from odoo.addons.styd_odoo_bridge.models.bridge_orm import (
    ORM_HR_FIELDS, ORM_HR_MODELS, ORM_MEMBER_RIGHTS_CTX, StydOrmError, model_has_access,
)

from .channel_common import GROUPS, ChannelCase

# STYD's lists, copied by hand from STYD's HR read: a change on
# either side must be deliberate.
STYD_HR_FIELDS = {
    "hr.employee.public": {"id", "name", "active", "department_id", "job_id", "job_title", "parent_id",
                           "company_id", "work_email", "work_phone", "user_id", "tz", "leave_manager_id",
                           "attendance_manager_id", "expense_manager_id", "resource_calendar_id"},
    "hr.department": {"id", "name", "complete_name", "parent_id", "manager_id", "company_id", "active"},
    "hr.leave.report.calendar": {"id", "employee_id", "department_id", "company_id", "state", "duration",
                                 "start_datetime", "stop_datetime", "request_date_from", "request_date_to"},
    "hr.leave": {"id", "employee_id", "department_id", "employee_company_id", "user_id", "request_date_from",
                 "request_date_to", "date_from", "date_to", "number_of_days", "number_of_hours",
                 "number_of_hours_display", "state", "holiday_status_id", "work_entry_type_id"},
    "hr.leave.type": {"id", "name", "time_type", "requires_allocation", "unpaid", "company_id", "active"},
    "hr.work.entry.type": {"id", "name", "count_as", "requires_allocation", "unpaid", "time_off_selectable",
                           "active"},
    "hr.leave.allocation": {"id", "employee_id", "employee_company_id", "number_of_days", "max_leaves",
                            "leaves_taken", "date_from", "date_to", "state", "holiday_status_id",
                            "work_entry_type_id", "type_request_unit"},
    "hr.attendance": {"id", "employee_id", "check_in", "check_out", "worked_hours"},
    "resource.calendar.leaves": {"id", "date_from", "date_to", "calendar_id", "company_id", "resource_id"},
}
PUBLIC_HOLIDAYS = [["resource_id", "=", False]]
class MemberOrm:
    """The ORM as the channel calls it for a member: the entry points with
    ``member_rights=True`` and the pairing's owner."""

    ENTRY_POINTS = ("_orm_list_models", "_orm_model_fields", "_orm_search_read", "_orm_read_group")

    def __init__(self, orm, owner_uid):
        self._orm = orm
        self._owner_uid = owner_uid

    def __getattr__(self, name):
        if name in self.ENTRY_POINTS:
            method = getattr(self._orm, name)
            return lambda *a, **kw: method(*a, member_rights=True, owner_uid=self._owner_uid, **kw)
        return getattr(self._orm._orm_mode(True, self._owner_uid), name)


NEVER = ("hr.employee", "hr.contract", "hr.job", "hr.payslip", "hr.expense", "hr.applicant", "hr.version",
         "resource.calendar")


@tagged("post_install", "-at_install")
class TestHrLists(TransactionCase):
    def test_00_same_lists_as_styd(self):
        self.assertEqual(set(ORM_HR_FIELDS), set(STYD_HR_FIELDS))
        for model, fields in STYD_HR_FIELDS.items():
            self.assertEqual(set(ORM_HR_FIELDS[model]), fields, model)
        orm = self.env["styd.odoo.bridge.orm"]
        # 0.13.1: the other HR models are not in either list, and are read like every
        # installed model, as the asking Odoo user.
        for model in NEVER:
            self.assertNotIn(model, orm.MODEL_ALLOWLIST)
            self.assertNotIn(model, ORM_HR_MODELS)
            member = orm.with_context(**{ORM_MEMBER_RIGHTS_CTX: True})
            if model in self.env:
                member._orm_check_model(model)
            else:
                with self.assertRaises(StydOrmError) as ctx:
                    member._orm_check_model(model)
                self.assertEqual(ctx.exception.code, "model_not_installed", model)
        # 0.13: bank accounts are read with the asker's own Odoo rights, numbers as their last 4.
        self.assertNotIn("res.partner.bank", orm.MODEL_ALLOWLIST)
        orm.with_context(**{ORM_MEMBER_RIGHTS_CTX: True})._orm_check_model("res.partner.bank")


class HrCase(ChannelCase):
    """A plain employee and an HR officer, with time off and attendances (no test here)."""

    def setUp(self):
        super().setUp()
        for needed in ("hr.leave", "hr.attendance", "hr.employee.public"):
            if needed not in self.env:
                self.skipTest("hr_holidays and hr_attendance are not installed")
        Users = self.env["res.users"].with_context(no_reset_password=True)
        group_user = self.env.ref("base.group_user")
        # A plain employee: own time off and own attendance only, whatever the
        # database's demo data gives its default users. The groups are set
        # explicitly (on Odoo 18 base.group_user itself implies own attendance;
        # later versions name these groups), never taken from a default user or
        # group that demo data can turn into an officer.
        own_groups = [self.env.ref(x, raise_if_not_found=False) for x in (
            "hr_holidays.group_hr_holidays_employee", "hr_attendance.group_hr_attendance_own",
            "hr_attendance.group_hr_attendance_own_reader")]
        self.plain = Users.create({
            "name": "STYD HR plain", "login": "styd_hr_plain",
            GROUPS: [Command.set([group_user.id] + [g.id for g in own_groups if g])],
        })
        for officer_group in ("hr.group_hr_user", "hr_holidays.group_hr_holidays_user",
                              "hr_attendance.group_hr_attendance_officer"):
            if self.env.ref(officer_group, raise_if_not_found=False):
                self.assertFalse(self.plain.has_group(officer_group),
                                 "the plain employee is not an officer (%s)" % officer_group)
        officer_groups = [group_user, self.env.ref("hr.group_hr_user"),
                          self.env.ref("hr_holidays.group_hr_holidays_user")]
        attendance_officer = self.env.ref("hr_attendance.group_hr_attendance_officer", raise_if_not_found=False)
        if attendance_officer:
            officer_groups.append(attendance_officer)
        self.officer = Users.create({
            "name": "STYD HR officer", "login": "styd_hr_officer",
            GROUPS: [Command.set([g.id for g in officer_groups])],
        })
        Employee = self.env["hr.employee"]
        self.emp_plain = Employee.create({"name": "STYD Plain Employee", "user_id": self.plain.id,
                                          "mobile_phone": "+32 470 00 00 01"})
        self.emp_officer = Employee.create({"name": "STYD Officer Employee", "user_id": self.officer.id})
        self.emp_other = Employee.create({"name": "STYD Other Employee", "mobile_phone": "+32 470 99 99 99",
                                          "private_email": "other.private@example.com"})
        if "hr.leave.type" in self.env:
            LeaveType = self.env["hr.leave.type"]
            no_allocation = False if LeaveType._fields["requires_allocation"].type == "boolean" else "no"  # 19: Boolean
            self.leave_type = LeaveType.create({
                "name": "STYD paid leave", "requires_allocation": no_allocation, "time_type": "leave",
                "company_id": False,
            })
            self.type_field = "holiday_status_id"
        else:  # Odoo 20: time off types are work entry types
            self.leave_type = self.env["hr.work.entry.type"].create({
                "name": "STYD paid leave", "code": "STYDPL", "requires_allocation": False,
                "time_off_selectable": True, "count_as": "absence",
            })
            self.type_field = "work_entry_type_id"
        Leave = self.env["hr.leave"].with_context(mail_create_nolog=True, mail_notrack=True)
        self.leave_plain = Leave.create({
            "name": "plain leave", "employee_id": self.emp_plain.id, self.type_field: self.leave_type.id,
            "request_date_from": "2026-03-02", "request_date_to": "2026-03-03",
        })
        self.leave_other = Leave.create({
            "name": "other leave (private reason)", "employee_id": self.emp_other.id,
            self.type_field: self.leave_type.id,
            "request_date_from": "2026-03-09", "request_date_to": "2026-03-10",
        })
        Attendance = self.env["hr.attendance"]
        self.att_plain = Attendance.create({"employee_id": self.emp_plain.id, "check_in": "2026-03-04 08:00:00",
                                            "check_out": "2026-03-04 16:00:00"})
        self.att_other = Attendance.create({"employee_id": self.emp_other.id, "check_in": "2026-03-04 09:00:00",
                                            "check_out": "2026-03-04 17:00:00"})
        # An approved pairing of this database (the executor reads its row).
        self.pairing = {"pairing_id": self.make_pairing().pairing_id, "owner_uid": self.admin.id}

    # -- helpers ------------------------------------------------------------------------
    def run_op(self, op, args, member):
        self.sync()
        fields = {"v": 1, "id": str(uuid.uuid4()), "ts": 0, "op": op, "member_uid": member.id,
                  "pairing_id": self.pairing["pairing_id"], "args_json": "{}"}
        out = ex.execute_request(self.dbname, self.pairing, fields, args, registry=self.registry)
        self.reload()
        self.assertTrue(out["ok"], out)
        return out

    def member_orm(self, user):
        ctx = ex.member_context(user)
        orm = self.env["styd.odoo.bridge.orm"].with_user(user).with_context(**ctx)
        return MemberOrm(orm, self.admin.id)

    def assertRefused(self, codes, fn, *args, **kwargs):
        with self.assertRaises(StydOrmError) as ctx:
            fn(*args, **kwargs)
        self.assertIn(ctx.exception.code, codes, (args, kwargs))
        return ctx.exception

    def odoo_ids(self, user, model, domain):
        """What Odoo itself lets this user read (access rights and record rules)."""
        Model = self.env[model].with_user(user).with_context(allowed_company_ids=user.company_ids.ids)
        if not model_has_access(Model, "read"):
            return None
        return set(Model.search(domain).ids)


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestHrRead(HrCase):
    """The 0.12 HR wall, as an older STYD reads it (no "rules")."""

    # -- the sudo routes ------------------------------------------------------------------
    def test_01_sudo_routes_refuse_hr(self):
        orm = self.env["styd.odoo.bridge.orm"].sudo()
        for model in ORM_HR_MODELS:
            self.assertRefused({"model_not_allowed"}, orm._orm_search_read, model, fields=["id"])
            self.assertRefused({"model_not_allowed"}, orm._orm_read_group, model, group_by=["id"])
            self.assertRefused({"model_not_allowed"}, orm._orm_model_fields, model)
        self.assertFalse([m for m in orm._orm_list_models() if m["model"].startswith("hr.")])
        # 0.13.1: hr.employee itself is read like every installed model, as the member.
        out = self.run_op("orm.search_read", {"model": "hr.employee", "fields": ["name"]}, self.officer)
        self.assertEqual(out["status"], 200, out["body"])

    # -- an HR officer sees what Odoo lets them see -------------------------------------------
    def test_10_officer_sees_what_odoo_lets_them_see(self):
        ours = [self.emp_plain.id, self.emp_other.id, self.emp_officer.id]
        for model, fields in (
            ("hr.leave", ["employee_id", "state", "number_of_days", self.type_field]),
            ("hr.attendance", ["employee_id", "check_in", "check_out", "worked_hours"]),
        ):
            domain = [["employee_id", "in", ours]]
            out = self.run_op("orm.search_read", {"model": model, "fields": fields, "domain": domain}, self.officer)
            expected = self.odoo_ids(self.officer, model, domain)
            if expected is None:
                self.assertEqual(out["status"], 403, model)
                continue
            self.assertEqual(out["status"], 200, out["body"])
            self.assertEqual(out["body"]["access_mode"], "member_rights")
            self.assertEqual({r["id"] for r in out["body"]["records"]}, expected, model)
        leaves = self.run_op("orm.search_read", {"model": "hr.leave", "fields": ["employee_id"],
                                                 "domain": [["employee_id", "in", ours]]}, self.officer)
        self.assertIn(self.leave_other.id, {r["id"] for r in leaves["body"]["records"]},
                      "a Time Off officer reads everyone's time off, as in Odoo")
        group = self.run_op("orm.read_group", {"model": "hr.leave", "group_by": ["employee_id"],
                                               "aggregates": ["number_of_days:sum"],
                                               "domain": [["employee_id", "in", ours]]}, self.officer)
        self.assertEqual(group["status"], 200, group["body"])
        self.assertEqual({g["employee_id"][0] for g in group["body"]["groups"]},
                         {self.emp_plain.id, self.emp_other.id})

    # -- a plain employee does not see others' private data -----------------------------------
    def test_11_plain_employee_sees_only_their_own(self):
        ours = [self.emp_plain.id, self.emp_other.id, self.emp_officer.id]
        for model, fields, own in (
            ("hr.leave", ["employee_id", "state", "number_of_days"], self.leave_plain.id),
            ("hr.attendance", ["employee_id", "check_in", "worked_hours"], self.att_plain.id),
        ):
            domain = [["employee_id", "in", ours]]
            out = self.run_op("orm.search_read", {"model": model, "fields": fields, "domain": domain}, self.plain)
            expected = self.odoo_ids(self.plain, model, domain)
            if expected is None:
                self.assertEqual(out["status"], 403, model)
                continue
            got = {r["id"] for r in out["body"]["records"]}
            self.assertEqual(got, expected, model)
            self.assertEqual(got, {own}, "%s: only the employee's own rows" % model)
        out = self.run_op("orm.read_group", {"model": "hr.leave", "group_by": ["employee_id"],
                                             "aggregates": ["number_of_days:sum"],
                                             "domain": [["employee_id", "in", ours]]}, self.plain)
        self.assertIn("groups", out["body"], out)
        self.assertEqual({g["employee_id"][0] for g in out["body"]["groups"]}, {self.emp_plain.id},
                         "a total never folds in someone else's time off")
        # The directory is public in Odoo (names, jobs); private columns never come out.
        out = self.run_op("orm.search_read", {"model": "hr.employee.public", "fields": ["name", "work_email"],
                                              "domain": [["id", "in", ours]]}, self.plain)
        self.assertEqual(out["status"], 200)
        self.assertEqual({r["id"] for r in out["body"]["records"]}, set(ours))
        self.assertTrue(all(set(r) == {"id", "name", "work_email"} for r in out["body"]["records"]))
        for field in ("mobile_phone", "private_email", "birthday", "km_home_work"):
            out = self.run_op("orm.search_read", {"model": "hr.employee.public", "fields": ["name", field]},
                              self.plain)
            self.assertEqual((out["status"], out["body"]["error"]), (400, "field_not_allowed"), field)
            out = self.run_op("orm.search_read", {"model": "hr.employee.public", "fields": ["name"],
                                                  "domain": [[field, "!=", False]]}, self.plain)
            self.assertEqual((out["status"], out["body"]["error"]), (400, "field_not_allowed"), field)
        # The officer is walled the same way: the wall takes no role.
        out = self.run_op("orm.search_read", {"model": "hr.employee.public", "fields": ["mobile_phone"]},
                          self.officer)
        self.assertEqual((out["status"], out["body"]["error"]), (400, "field_not_allowed"))
        self.assertNotIn("+32 470", str(out))

    # -- every left-out field is refused --------------------------------------------------------
    def test_20_every_left_out_field_is_refused(self):
        orm = self.member_orm(self.officer)
        checked = 0
        for model in sorted(ORM_HR_MODELS):
            if model not in self.env:
                continue
            allowed = set(ORM_HR_FIELDS[model])
            meta = self.env[model].fields_get()
            left_out = sorted(set(meta) - allowed)
            self.assertTrue(left_out, model)
            for fname in left_out:
                self.assertRefused({"field_not_allowed"}, orm._orm_search_read, model, fields=["id", fname])
                self.assertRefused({"field_not_allowed", "operator_not_allowed", "domain_invalid"},
                                   orm._orm_search_read, model, fields=["id"], domain=[[fname, "!=", False]])
                self.assertRefused({"field_not_allowed", "order_invalid"},
                                   orm._orm_search_read, model, fields=["id"], order=fname)
                self.assertRefused({"field_not_allowed"}, orm._orm_read_group, model, group_by=[fname])
                self.assertRefused({"field_not_allowed"}, orm._orm_read_group, model,
                                   group_by=["id"], aggregates=["%s:sum" % fname])
                checked += 1
            # A read that names no field would return every field: refused.
            self.assertRefused({"field_not_allowed"}, orm._orm_search_read, model)
            self.assertRefused({"field_not_allowed"}, orm._orm_read_group, model)
            # orm.fields describes the wall's fields only.
            described = {f["name"] for f in orm._orm_model_fields(model)}
            self.assertTrue(described <= allowed, (model, described - allowed))
        self.assertGreater(checked, 100)

    def test_21_listed_fields_are_readable(self):
        """The wall's own lists work end to end (the fields this Odoo has)."""
        orm = self.member_orm(self.officer)
        for model in sorted(ORM_HR_MODELS):
            if model not in self.env:
                continue
            meta = self.env[model].fields_get()
            fields = [f for f in ORM_HR_FIELDS[model] if f in meta and f != "id"]
            try:
                domain = PUBLIC_HOLIDAYS if model == "resource.calendar.leaves" else None
                out = orm._orm_search_read(model, fields=fields, domain=domain, limit=5)
            except Exception as exc:  # an AccessError is Odoo's own answer, not the wall's
                self.assertNotIsInstance(exc, StydOrmError, (model, getattr(exc, "code", exc)))
                continue
            self.assertIsInstance(out["records"], list, model)

    def test_22_hr_company_scope(self):
        """STYD's company scope applies on top of Odoo's rules (employee_company_id for time off)."""
        company2 = self.env["res.company"].create({"name": "STYD HR second"})
        self.officer.write({"company_ids": [Command.link(company2.id)]})
        emp2 = self.env["hr.employee"].create({"name": "STYD second-company employee", "company_id": company2.id})
        leave2 = self.env["hr.leave"].with_context(mail_create_nolog=True).create({
            "name": "c2 leave", "employee_id": emp2.id, self.type_field: self.leave_type.id,
            "request_date_from": "2026-03-16", "request_date_to": "2026-03-16",
        })
        args = {"model": "hr.leave", "fields": ["employee_id"],
                "domain": [["employee_id", "in", [emp2.id, self.emp_other.id]]]}
        first = self.officer.company_id.id
        ids = {r["id"] for r in self.run_op("orm.search_read", dict(args, company_ids=[first]),
                                            self.officer)["body"]["records"]}
        self.assertEqual(ids, {self.leave_other.id})
        ids = {r["id"] for r in self.run_op("orm.search_read", dict(args, company_ids=[company2.id]),
                                            self.officer)["body"]["records"]}
        self.assertEqual(ids, {leave2.id})
        att2 = self.env["hr.attendance"].create({"employee_id": emp2.id, "check_in": "2026-03-05 08:00:00",
                                                 "check_out": "2026-03-05 12:00:00"})
        self.officer.write({GROUPS: [Command.link(self.env.ref("hr_attendance.group_hr_attendance_manager").id)]})
        att = self.run_op("orm.search_read", {"model": "hr.attendance", "fields": ["employee_id"],
                                              "company_ids": [company2.id],
                                              "domain": [["employee_id", "in", [emp2.id, self.emp_other.id]]]},
                          self.officer)
        self.assertEqual({r["id"] for r in att["body"]["records"]}, {att2.id},
                         "attendance is scoped through the employee's company")


    def test_23_public_holidays_and_employee_managers(self):
        """Public holidays (resource.calendar.leaves with no resource), with STYD's
        company scope and the asker's own rights; never a person's leave row. The
        directory's manager and schedule fields, where the version has them."""
        company2 = self.env["res.company"].create({"name": "STYD HR holidays second"})
        self.officer.write({"company_ids": [Command.link(company2.id)]})
        first = self.officer.company_id
        Holidays = self.env["resource.calendar.leaves"]
        calendar1 = first.resource_calendar_id or self.env["resource.calendar"].create(
            {"name": "STYD calendar 1", "company_id": first.id})
        calendar2 = self.env["resource.calendar"].create({"name": "STYD calendar 2", "company_id": company2.id})
        h1 = Holidays.create({"name": "STYD holiday 1", "calendar_id": calendar1.id,
                              "date_from": "2026-05-01 00:00:00", "date_to": "2026-05-01 23:59:59"})
        h2 = Holidays.create({"name": "STYD holiday 2", "calendar_id": calendar2.id,
                              "date_from": "2026-05-08 00:00:00", "date_to": "2026-05-08 23:59:59"})
        self.assertEqual((h1.company_id, h2.company_id), (first, company2))
        personal = Holidays.create({"name": "STYD personal leave row", "calendar_id": calendar1.id,
                                    "resource_id": self.emp_other.resource_id.id,
                                    "date_from": "2026-05-11 00:00:00", "date_to": "2026-05-11 23:59:59"})
        ours = [h1.id, h2.id, personal.id]
        fields = ["date_from", "date_to", "calendar_id", "company_id"]
        for user in (self.plain, self.officer):
            domain = [["id", "in", ours], ["resource_id", "=", False]]
            out = self.run_op("orm.search_read", {"model": "resource.calendar.leaves", "fields": fields,
                                                  "domain": domain}, user)
            self.assertEqual(out["status"], 200, out["body"])
            self.assertEqual(out["body"]["access_mode"], "member_rights")
            got = {r["id"] for r in out["body"]["records"]}
            expected = self.odoo_ids(user, "resource.calendar.leaves",
                                     [("id", "in", ours), ("resource_id", "=", False),
                                      ("company_id", "in", user.company_ids.ids)])
            self.assertEqual(got, expected, user.login)
            self.assertIn(h1.id, got, user.login)
            self.assertNotIn(personal.id, got, user.login)
            self.assertTrue(all(set(r) == {"id"} | set(fields) for r in out["body"]["records"]))
            # Not public-holidays-only: refused, however it is written.
            for bad in ([["id", "in", ours]], [["resource_id", "!=", False]],
                        ["|", ["resource_id", "=", False], ["id", "in", ours]],
                        ["!", ["resource_id", "!=", False]]):
                out = self.run_op("orm.search_read", {"model": "resource.calendar.leaves", "fields": fields,
                                                      "domain": bad}, user)
                self.assertEqual(out["status"], 400, bad)
                self.assertIn(out["body"]["error"], ("field_not_allowed", "domain_invalid"), bad)
            out = self.run_op("orm.read_group", {"model": "resource.calendar.leaves", "group_by": ["company_id"],
                                                 "domain": [["id", "in", ours]]}, user)
            self.assertEqual((out["status"], out["body"]["error"]), (400, "field_not_allowed"))
            out = self.run_op("orm.search_read", {"model": "resource.calendar.leaves", "fields": ["name"],
                                                  "domain": PUBLIC_HOLIDAYS}, user)
            self.assertEqual((out["status"], out["body"]["error"]), (400, "field_not_allowed"))
        # STYD's company scope on top of Odoo's rules: no company, or one of the read's.
        args = {"model": "resource.calendar.leaves", "fields": ["company_id"],
                "domain": [["id", "in", ours], ["resource_id", "=", False]]}
        ids = {r["id"] for r in self.run_op("orm.search_read", dict(args, company_ids=[first.id]),
                                            self.officer)["body"]["records"]}
        self.assertEqual(ids, {h1.id})
        ids = {r["id"] for r in self.run_op("orm.search_read", dict(args, company_ids=[company2.id]),
                                            self.officer)["body"]["records"]}
        self.assertEqual(ids, {h2.id})
        # The sudo routes refuse it without "rules": "owner_v1" (0.12); resource.calendar is read
        # like every installed model (0.13.1).
        self.assertRefused({"model_not_allowed"}, self.env["styd.odoo.bridge.orm"].sudo()._orm_search_read,
                           "resource.calendar.leaves", fields=["date_from"], domain=PUBLIC_HOLIDAYS)
        out = self.run_op("orm.search_read", {"model": "resource.calendar", "fields": ["name"]}, self.officer)
        self.assertEqual(out["status"], 200, out["body"])
        # The directory's manager and schedule fields: read and filtered as the member.
        self.emp_plain.write({"parent_id": self.emp_officer.id})
        # Where the version has them, and as far as Odoo's own field groups let this user read them.
        public = self.env["hr.employee.public"]._fields
        present = [f for f in ("leave_manager_id", "attendance_manager_id", "expense_manager_id",
                               "resource_calendar_id") if f in public]
        self.assertIn("resource_calendar_id", present)
        visible = self.env["hr.employee.public"].with_user(self.plain).fields_get()
        for field in [f for f in present if f not in visible]:
            out = self.run_op("orm.search_read", {"model": "hr.employee.public", "fields": ["name", field]},
                              self.plain)
            self.assertEqual((out["status"], out["body"]["error"]), (400, "field_not_allowed"), field)
        present = [f for f in present if f in visible]
        out = self.run_op("orm.search_read", {"model": "hr.employee.public", "fields": ["name"] + present,
                                              "domain": [["id", "=", self.emp_plain.id]]}, self.plain)
        self.assertEqual(out["status"], 200, out["body"])
        row = out["body"]["records"][0]
        self.assertEqual(set(row), {"id", "name"} | set(present))
        self.assertEqual(row["resource_calendar_id"] and row["resource_calendar_id"][0],
                         self.emp_plain.resource_calendar_id.id or False)
        for field in present:
            value = self.emp_plain[field].id
            if not value:
                continue
            out = self.run_op("orm.search_read", {"model": "hr.employee.public", "fields": ["name"],
                                                  "domain": [[field, "=", value],
                                                             ["id", "=", self.emp_plain.id]]}, self.plain)
            self.assertEqual({r["id"] for r in out["body"]["records"]}, {self.emp_plain.id}, field)

@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestPayOnAnalyticLines(ChannelCase):
    def test_amount_only_on_journal_items(self):
        if "account.analytic.line" not in self.env:
            self.skipTest("account is not installed")
        orm = self.env["styd.odoo.bridge.orm"].sudo()
        model = "account.analytic.line"
        journal_item = orm._orm_journal_item_field(model)  # move_id on Odoo 15
        journal_items = [[journal_item, "!=", False]]

        def refused(code, **kw):
            with self.assertRaises(StydOrmError) as ctx:
                (orm._orm_read_group if "group_by" in kw or "aggregates" in kw else orm._orm_search_read)(model, **kw)
            self.assertEqual(ctx.exception.code, code, kw)

        # Not journal-items-only: a timesheet read, which follows the HR rules and is
        # never served by the sudo routes (the amount with it).
        refused("model_not_allowed", fields=["amount"])
        refused("model_not_allowed", fields=["name"], domain=[["amount", "<", 0]])
        refused("model_not_allowed", fields=["name"], order="amount desc")
        refused("model_not_allowed", group_by=["account_id"], aggregates=["amount:sum"])
        refused("model_not_allowed", fields=["amount"], domain=["|", [journal_item, "!=", False], ["id", ">", 0]])
        refused("model_not_allowed", fields=["amount"], domain=["!", [journal_item, "=", False]])
        refused("model_not_allowed", fields=["amount"], domain=[[journal_item, "=", False]])
        refused("model_not_allowed", fields=["unit_amount", "name", "date"])
        # The ledger reader's reads stay open.
        self.assertIn("records", orm._orm_search_read(model, fields=["amount", "date"], domain=journal_items))
        self.assertIn("groups", orm._orm_read_group(model, group_by=["account_id"], aggregates=["amount:sum"],
                                                    domain=journal_items + [["date", ">=", "2026-01-01"]]))


OWNER_V1 = {"rules": "owner_v1"}
DENIED = {"hidden": "odoo_access_denied"}


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestHrOpen(HrCase):
    """0.13.1, "rules": "owner_v1": HR is read like every installed model, as the asking
    Odoo user. What Odoo lets that user read comes back; a field Odoo refuses them comes
    back as Odoo's refusal for that field; secrets stay hidden."""

    def read(self, member, model, fields, domain=None, **extra):
        args = dict({"model": model, "fields": fields, "domain": domain or []}, **OWNER_V1, **extra)
        return self.run_op("orm.search_read", args, member)

    def odoo_shown(self, user, model, domain):
        """The ids Odoo's own search gives ``user`` (None when Odoo refuses the search). Not
        the access rights alone: Odoo itself lets every user search hr.employee's public card."""
        Model = self.env[model].with_user(user).with_context(allowed_company_ids=user.company_ids.ids)
        try:
            return set(Model.search(domain).ids)
        except AccessError:
            return None

    def odoo_read(self, user, records, fields):
        """Odoo's own read of ``records`` as ``user``: {id: {field: value}}, relations as ids."""
        rows = records.with_user(user).with_context(allowed_company_ids=user.company_ids.ids).read(fields, load=None)
        return {row["id"]: row for row in rows}

    def assertSameAsOdoo(self, user, records, fields, body):
        """The records Odoo shows ``user`` (record rules), each value as Odoo itself reads it."""
        shown = self.odoo_shown(user, records._name, [("id", "in", records.ids)])
        records = records.browse(sorted(shown or []))
        expected = self.odoo_read(user, records, fields) if records else {}
        self.assertEqual({r["id"] for r in body["records"]}, set(expected))
        for row in body["records"]:
            for fname in fields:
                ours, odoo = row[fname], expected[row["id"]][fname]
                if isinstance(ours, list) and len(ours) == 2 and not isinstance(odoo, list):  # many2one
                    ours = ours[0]
                elif isinstance(ours, dict) and "records" in ours:  # one2many / many2many
                    ours, odoo = [pair[0] for pair in ours["records"]], list(odoo or [])[:100]
                elif hasattr(odoo, "isoformat"):
                    odoo = str(odoo)[:len(ours) if isinstance(ours, str) else None]
                    ours = ours[:len(odoo)] if isinstance(ours, str) else ours
                self.assertEqual(ours, odoo, (records._name, row["id"], fname))

    def test_01_officer_reads_private_employee_fields(self):
        employees = self.emp_plain | self.emp_other
        fields = [f for f in ("name", "private_email", "mobile_phone", "work_email", "department_id",
                              "private_phone", "private_street", "emergency_contact", "birthday")
                  if f in self.env["hr.employee"]._fields]
        out = self.read(self.officer, "hr.employee", fields, [["id", "in", employees.ids]])
        self.assertEqual(out["status"], 200, out["body"])
        self.assertEqual(out["body"]["access_mode"], "member_rights")
        self.assertSameAsOdoo(self.officer, employees, fields, out["body"])
        rows = {r["id"]: r for r in out["body"]["records"]}
        if not self.env["hr.employee"]._fields["private_email"].related:  # 15, 16: the private address's email
            self.assertEqual(rows[self.emp_other.id]["private_email"], "other.private@example.com")
        self.assertNotIn(DENIED, list(rows[self.emp_other.id].values()))

    def test_02_plain_user_reads_own_card_and_gets_odoos_refusal(self):
        Employee = self.env["hr.employee"].with_user(self.plain)
        visible = Employee.fields_get()
        fields = ["name", "work_email", "department_id", "private_email"]
        self.assertNotIn("private_email", visible, "Odoo keeps private_email for HR officers")
        out = self.read(self.plain, "hr.employee", fields, [["id", "=", self.emp_plain.id]])
        self.assertEqual(out["status"], 200, out["body"])
        row = out["body"]["records"][0]
        self.assertEqual(row["id"], self.emp_plain.id)
        self.assertEqual(row["name"], self.emp_plain.name)
        self.assertEqual(row["private_email"], DENIED, "Odoo's refusal for that field, never a failed read")
        # Every other field the user may read comes back as Odoo reads it.
        self.assertSameAsOdoo(self.plain, self.emp_plain, ["name", "work_email", "department_id"], out["body"])
        # Without the flag: hr.employee is still read like any installed model (0.13), and a
        # field Odoo keeps from this user comes back as Odoo's refusal.
        out = self.run_op("orm.search_read", {"model": "hr.employee", "fields": ["name", "private_email"],
                                              "domain": [["id", "=", self.emp_plain.id]]}, self.plain)
        self.assertEqual((out["status"], out["body"]["records"][0]["private_email"]), (200, DENIED))
        # A field that does not exist is still an error.
        out = self.read(self.plain, "hr.employee", ["name", "x_no_such_field"], [["id", "=", self.emp_plain.id]])
        self.assertEqual((out["status"], out["body"]["error"]), (400, "field_not_allowed"))

    def test_03_leave_attendance_calendar_beyond_the_old_wall(self):
        leaves = self.leave_plain | self.leave_other
        leave_fields = [f for f in ("employee_id", "name", "private_name", "state", "number_of_days",
                                    self.type_field, "notes")
                        if f in self.env["hr.leave"]._fields]
        out = self.read(self.officer, "hr.leave", leave_fields, [["id", "in", leaves.ids]])
        self.assertEqual(out["status"], 200, out["body"])
        self.assertSameAsOdoo(self.officer, leaves, leave_fields, out["body"])
        # 0.12 (no flag): the same read stays walled.
        out = self.run_op("orm.search_read", {"model": "hr.leave", "fields": ["employee_id", "name"],
                                              "domain": [["id", "in", leaves.ids]]}, self.officer)
        self.assertEqual((out["status"], out["body"]["error"]), (400, "field_not_allowed"))
        attendances = self.att_plain | self.att_other
        att_fields = [f for f in ("employee_id", "check_in", "check_out", "worked_hours", "overtime_hours",
                                  "in_mode", "in_ip_address") if f in self.env["hr.attendance"]._fields]
        out = self.read(self.officer, "hr.attendance", att_fields, [["id", "in", attendances.ids]])
        self.assertEqual(out["status"], 200, out["body"])
        self.assertSameAsOdoo(self.officer, attendances, [f for f in att_fields if f not in ("check_in", "check_out")],
                              out["body"])
        calendar = self.env.company.resource_calendar_id
        cal_fields = [f for f in ("name", "hours_per_day", "tz", "attendance_ids") if f in calendar._fields]
        out = self.read(self.officer, "resource.calendar", cal_fields, [["id", "=", calendar.id]])
        self.assertEqual(out["status"], 200, out["body"])
        self.assertSameAsOdoo(self.officer, calendar, cal_fields, out["body"])
        # Group by on an HR model, with the flag: Odoo's own groups.
        out = self.run_op("orm.read_group", dict({"model": "hr.leave", "group_by": ["employee_id"],
                                                  "domain": [["id", "in", leaves.ids]]}, **OWNER_V1), self.officer)
        self.assertEqual(out["status"], 200, out["body"])
        self.assertEqual({g["employee_id"][0] for g in out["body"]["groups"]}, {self.emp_plain.id, self.emp_other.id})

    def test_04_plain_user_gets_what_odoo_gives(self):
        """The plain employee: their own time off and attendance, as Odoo gives them."""
        for model, records in (("hr.leave", self.leave_plain | self.leave_other),
                               ("hr.attendance", self.att_plain | self.att_other)):
            expected = self.odoo_shown(self.plain, model, [("id", "in", records.ids)])
            out = self.read(self.plain, model, ["employee_id"], [["id", "in", records.ids]])
            if expected is None:
                self.assertEqual((out["status"], out["body"]["error"]), (403, "odoo_access_denied"), model)
                continue
            self.assertEqual(out["status"], 200, out["body"])
            self.assertEqual({r["id"] for r in out["body"]["records"]}, expected, model)

    def test_05_contracts_and_versions(self):
        """hr.contract (Odoo 15 to 18, hr_contract) or hr.version (19+): read as the officer."""
        models = [m for m in ("hr.contract", "hr.version") if m in self.env]
        if not models:
            self.skipTest("no contract model installed")
        for model in models:
            Model = self.env[model]
            records = Model.search([("employee_id", "in", (self.emp_plain | self.emp_other).ids)])
            if not records and model == "hr.contract":
                values = {"name": "STYD contract", "employee_id": self.emp_other.id, "wage": 4321.0,
                          "date_start": "2026-01-01"}
                records = Model.create(values)
            fields = [f for f in ("employee_id", "wage", "date_start", "state", "date_version")
                      if f in Model._fields]
            out = self.read(self.officer, model, fields, [["id", "in", records.ids]])
            expected = self.odoo_shown(self.officer, model, [("id", "in", records.ids)])
            if expected is None:
                self.assertEqual((out["status"], out["body"]["error"]), (403, "odoo_access_denied"), model)
                continue
            self.assertEqual(out["status"], 200, out["body"])
            self.assertEqual({r["id"] for r in out["body"]["records"]}, expected, model)
            visible = Model.with_user(self.officer).fields_get()
            for row in out["body"]["records"]:
                for fname in fields:
                    if fname not in visible:
                        self.assertEqual(row[fname], DENIED, (model, fname))
            if "wage" in visible and expected:
                self.assertSameAsOdoo(self.officer, records.browse(sorted(expected)), ["wage"], out["body"])

    def test_06_timesheet_amounts(self):
        if "account.analytic.line" not in self.env or "project_id" not in self.env["account.analytic.line"]._fields:
            self.skipTest("hr_timesheet is not installed")
        project = self.env["project.project"].create({"name": "STYD 0.13.1 project"})
        line = self.env["account.analytic.line"].create({
            "name": "STYD timesheet", "project_id": project.id, "employee_id": self.emp_plain.id,
            "unit_amount": 2.0, "date": "2026-03-04"})
        line.amount = -77.0
        args = {"model": "account.analytic.line", "fields": ["employee_id", "unit_amount", "amount", "name"],
                "domain": [["id", "=", line.id]]}
        out = self.run_op("orm.search_read", dict(args, **OWNER_V1), self.admin)
        self.assertEqual(out["status"], 200, out["body"])
        self.assertEqual(out["body"]["records"][0]["amount"], -77.0)
        self.assertSameAsOdoo(self.admin, line, ["employee_id", "unit_amount", "amount", "name"], out["body"])
        # 0.12 (no flag): the pay on a timesheet line stays walled.
        out = self.run_op("orm.search_read", args, self.admin)
        self.assertEqual((out["status"], out["body"]["error"]), (400, "field_not_allowed"))
        # The sudo route, with the flag: a timesheet read is read as the reporting user, never sudo.
        self.env["styd.odoo.bridge.service"]._icp_set("styd_odoo_bridge.connector_owner_user_id", str(self.plain.id))
        orm = self.env["styd.odoo.bridge.orm"].sudo()
        expected = self.odoo_shown(self.plain, "account.analytic.line", [("id", "=", line.id)])
        try:
            got = orm._orm_search_read("account.analytic.line", fields=["unit_amount"],
                                       domain=[["id", "=", line.id]], rules="owner_v1")
            self.assertEqual({r["id"] for r in got["records"]}, expected or set())
        except AccessError:
            self.assertIsNone(expected)

    def test_07_sudo_route_reads_hr_as_the_reporting_user(self):
        """With the flag, the HTTP routes read HR as the reporting user (never sudo)."""
        self.env["styd.odoo.bridge.service"]._icp_set("styd_odoo_bridge.connector_owner_user_id",
                                                      str(self.plain.id))
        orm = self.env["styd.odoo.bridge.orm"].sudo()
        leaves = self.leave_plain | self.leave_other
        got = orm._orm_search_read("hr.leave", fields=["employee_id"], domain=[["id", "in", leaves.ids]],
                                   rules="owner_v1")
        self.assertEqual({r["id"] for r in got["records"]},
                         self.odoo_shown(self.plain, "hr.leave", [("id", "in", leaves.ids)]))
        self.assertRefused({"model_not_allowed"}, orm._orm_search_read, "hr.leave", fields=["employee_id"])

    def test_08_secrets_stay_hidden(self):
        out = self.read(self.officer, "res.users", ["name", "password"], [["id", "=", self.plain.id]])
        self.assertEqual(out["status"], 200, out["body"])
        self.assertEqual(out["body"]["records"][0]["password"], {"hidden": "secret"})
        for model in ("ir.config_parameter", "res.users.apikeys"):
            out = self.read(self.admin, model, ["id"])
            self.assertEqual((out["status"], out["body"]["error"]), (400, "model_not_allowed"), model)
        if "ir.mail_server" in self.env:
            out = self.read(self.admin, "ir.mail_server", ["name", "smtp_user", "smtp_pass"])
            self.assertEqual(out["status"], 200, out["body"])
            for row in out["body"]["records"]:
                self.assertEqual((row["smtp_user"], row["smtp_pass"]), ({"hidden": "secret"}, {"hidden": "secret"}))

    # -- the fields route ("describe"), 0.13.1: as Odoo decides -----------------------------
    SECRET_KINDS = ("secret", "last4", "code", "file")

    def fields_of(self, member, model, **extra):
        return self.run_op("orm.fields", dict({"model": model}, **OWNER_V1, **extra), member)

    def odoo_fields(self, user, model):
        return self.env[model].with_user(user).with_context(allowed_company_ids=user.company_ids.ids).fields_get()

    def test_09_plain_user_describes_hr_employee(self):
        """An ordinary user: 200, every field listed, the ones Odoo keeps from them marked
        as Odoo's refusal; the public fields listed as is, and a read of them works."""
        self.assertIsNotNone(self.odoo_shown(self.plain, "hr.employee", []), "Odoo lets every user search")
        out = self.fields_of(self.plain, "hr.employee")
        self.assertEqual(out["status"], 200, out["body"])
        listed = {f["name"]: f for f in out["body"]["fields"]}
        self.assertEqual(set(listed), set(self.env["hr.employee"]._fields))
        self.assertEqual(listed["private_email"].get("hidden"), "odoo_access_denied")
        visible = self.odoo_fields(self.plain, "hr.employee")
        for fname, entry in listed.items():
            if fname not in visible:  # Odoo's fields_get keeps it from this user
                self.assertIn(entry.get("hidden"), ("odoo_access_denied",) + self.SECRET_KINDS, fname)
        public = [f for f in ("name", "work_email", "department_id", "job_title", "work_phone") if f in listed]
        for fname in public:
            self.assertNotIn("hidden", listed[fname], fname)
        # hr.employee was never in the 0.12 HR list: without the flag it is described the
        # same way (an installed model).
        plain = self.run_op("orm.fields", {"model": "hr.employee"}, self.plain)
        self.assertEqual((plain["status"], plain["body"]["fields"]), (200, out["body"]["fields"]))
        out = self.read(self.plain, "hr.employee", public, [["id", "=", self.emp_other.id]])
        self.assertEqual(out["status"], 200, out["body"])
        self.assertSameAsOdoo(self.plain, self.emp_other, public, out["body"])

    def test_10_officer_describes_every_field(self):
        """An HR officer: every field listed, none hidden but secrets."""
        out = self.fields_of(self.officer, "hr.employee")
        self.assertEqual(out["status"], 200, out["body"])
        listed = {f["name"]: f for f in out["body"]["fields"]}
        self.assertEqual(set(listed), set(self.env["hr.employee"]._fields))
        visible = self.odoo_fields(self.officer, "hr.employee")
        for fname in ("private_email", "name", "department_id"):
            self.assertNotIn("hidden", listed[fname], fname)
        record = self.emp_other.with_user(self.officer).with_context(
            allowed_company_ids=self.officer.company_ids.ids)
        for fname, entry in listed.items():
            kind = entry.get("hidden")
            if fname not in visible:  # a field of a group the officer is not in: never shown as is
                self.assertIsNotNone(kind, fname)
            elif kind == "odoo_access_denied":  # only where Odoo's own read refuses the officer
                with self.assertRaises(AccessError, msg=fname):
                    record.read([fname], load=None)
            else:
                self.assertIn(kind, (None,) + self.SECRET_KINDS, fname)

    def test_11_a_model_odoo_refuses_is_403(self):
        """A model Odoo itself refuses this user (its own search raises): 403."""
        refused = [m for m in ("hr.version", "hr.contract", "hr.leave.allocation", "ir.cron", "res.users.log",
                               "base.automation", "ir.actions.server")
                   if m in self.env and self.odoo_shown(self.plain, m, []) is None]
        self.assertTrue(refused, "a model Odoo refuses an ordinary user")
        for model in refused:
            out = self.fields_of(self.plain, model)
            body = out["body"]
            if body.get("error") == "model_not_allowed":  # closed by the secret rule: not ours to test here
                continue
            self.assertEqual((out["status"], body.get("error")), (403, "odoo_access_denied"), (model, body))
        # The models list says the same as Odoo's own search.
        out = self.run_op("orm.models", {"installed": True}, self.plain)
        listed = {m["model"]: m["allowed"] for m in out["body"]["models"]}
        self.assertTrue(listed.get("hr.employee"), "Odoo lets every user read an employee's public card")
        for model in refused:
            if model in listed:
                self.assertFalse(listed[model], model)

    def test_12_secret_models_still_refused_and_sudo_route(self):
        for model in ("ir.config_parameter", "res.users.apikeys"):
            out = self.fields_of(self.admin, model)
            self.assertEqual((out["status"], out["body"]["error"]), (400, "model_not_allowed"), model)
        out = self.fields_of(self.officer, "res.users")
        listed = {f["name"]: f for f in out["body"]["fields"]}
        self.assertEqual(listed["password"].get("hidden"), "secret")
        # The HTTP routes, with the flag: as the reporting user (an ordinary one here).
        self.env["styd.odoo.bridge.service"]._icp_set("styd_odoo_bridge.connector_owner_user_id",
                                                      str(self.plain.id))
        orm = self.env["styd.odoo.bridge.orm"].sudo()
        listed = {f["name"]: f for f in orm._orm_model_fields("hr.employee", rules="owner_v1")}
        self.assertEqual(listed["private_email"].get("hidden"), "odoo_access_denied")
        self.assertNotIn("hidden", listed["name"])
        # hr.employee was never in the 0.12 HR list: the same without the flag. A model of
        # the 0.12 HR list keeps 0.12's rule on the HTTP routes without the flag.
        self.assertEqual(orm._orm_model_fields("hr.employee"), orm._orm_model_fields("hr.employee", rules="owner_v1"))
        self.assertRefused({"model_not_allowed"}, orm._orm_model_fields, "hr.leave")
