"""HR, read as the asking Odoo user like every installed model: Odoo's own rights decide
(0.13.1 with "rules": "owner_v1", 0.14 with or without it; test_odoo_decides_0_14.py
compares the two)."""

import uuid

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase

from odoo.addons.styd_odoo_bridge.models import bridge_channel_executor as ex
from odoo.addons.styd_odoo_bridge.models.bridge_orm import (
    ORM_HR_MODELS, ORM_MEMBER_RIGHTS_CTX, StydOrmError, model_has_access,
)

from .channel_common import GROUPS, ChannelCase

OTHERS = ("hr.employee", "hr.contract", "hr.job", "hr.payslip", "hr.expense", "hr.applicant", "hr.version",
          "resource.calendar")


@tagged("post_install", "-at_install")
class TestHrLists(TransactionCase):
    def test_00_served_like_every_model(self):
        orm = self.env["styd.odoo.bridge.orm"]
        for model in sorted(ORM_HR_MODELS) + list(OTHERS):
            self.assertNotIn(model, orm.MODEL_ALLOWLIST)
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
    """HR over the channel, as an older STYD asks (no "rules")."""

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
        # 0.14: another field is read as Odoo's rights decide, never refused by this module.
        for user in (self.plain, self.officer):
            for field in ("mobile_phone", "private_email", "job_title"):
                if field not in self.env["hr.employee.public"]._fields:
                    continue
                out = self.run_op("orm.search_read", {"model": "hr.employee.public", "fields": ["name", field],
                                                      "domain": [["id", "in", ours]]}, user)
                self.assertEqual(out["status"], 200, out["body"])
                visible = field in self.env["hr.employee.public"].with_user(user).fields_get()
                for row in out["body"]["records"]:
                    self.assertEqual(row[field] == {"hidden": "odoo_access_denied"}, not visible, (user.login, field))

    def test_22_hr_company_scope(self):
        """The companies the question names: only those (Odoo's own rules, with those ticked)."""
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

    def test_23_public_holidays(self):
        """Public holidays and people's own leave rows: what Odoo gives each user."""
        Holidays = self.env["resource.calendar.leaves"]
        calendar = self.env.company.resource_calendar_id or self.env["resource.calendar"].create(
            {"name": "STYD calendar", "company_id": self.env.company.id})
        rows = Holidays.create([
            {"name": "STYD holiday", "calendar_id": calendar.id,
             "date_from": "2026-05-01 00:00:00", "date_to": "2026-05-01 23:59:59"},
            {"name": "STYD personal leave row", "calendar_id": calendar.id,
             "resource_id": self.emp_other.resource_id.id,
             "date_from": "2026-05-11 00:00:00", "date_to": "2026-05-11 23:59:59"}])
        for user in (self.plain, self.officer):
            for domain in ([["id", "in", rows.ids]], [["id", "in", rows.ids], ["resource_id", "=", False]]):
                out = self.run_op("orm.search_read", {"model": "resource.calendar.leaves", "domain": domain,
                                                      "fields": ["name", "date_from", "company_id"]}, user)
                self.assertEqual(out["status"], 200, out["body"])
                self.assertEqual({r["id"] for r in out["body"]["records"]},
                                 self.odoo_ids(user, "resource.calendar.leaves", domain), user.login)


@tagged("post_install", "-at_install", "-standard", "styd_bridge_deep")
class TestAnalyticLines(ChannelCase):
    def test_amounts_on_the_sudo_routes(self):
        """Journal-item lines with the routes' access mode, as before. Any other read of
        analytic lines is a timesheet read: 0.14, as the reporting user's own Odoo user."""
        if "account.analytic.line" not in self.env:
            self.skipTest("account is not installed")
        orm = self.env["styd.odoo.bridge.orm"].sudo()
        model = "account.analytic.line"
        user = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "STYD lines", "login": "styd_lines", GROUPS: [Command.set([
                self.env.ref("base.group_user").id, self.env.ref("account.group_account_manager").id])]})
        self.env["styd.odoo.bridge.service"]._icp_set("styd_odoo_bridge.connector_owner_user_id", str(user.id))
        journal_item = orm._orm_journal_item_field(model)  # move_id on Odoo 15
        journal_items = [[journal_item, "!=", False]]
        self.assertIn("records", orm._orm_search_read(model, fields=["amount", "date"], domain=journal_items))
        self.assertIn("groups", orm._orm_read_group(model, group_by=["account_id"], aggregates=["amount:sum"],
                                                    domain=journal_items + [["date", ">=", "2026-01-01"]]))
        Lines = self.env[model].with_user(user).with_context(allowed_company_ids=user.company_ids.ids)
        try:
            shown = Lines.search_count([])
        except AccessError:
            shown = None
        for ask in ({"fields": ["amount"]}, {"fields": ["name"], "order": "amount desc"}, {}):
            try:
                self.assertEqual(orm._orm_search_read(model, **ask)["count"], shown, ask)
            except AccessError:
                self.assertIsNone(shown)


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
        # 0.14: the same without the flag.
        out = self.run_op("orm.search_read", {"model": "hr.leave", "fields": leave_fields,
                                              "domain": [["id", "in", leaves.ids]]}, self.officer)
        self.assertEqual(out["status"], 200, out["body"])
        self.assertSameAsOdoo(self.officer, leaves, leave_fields, out["body"])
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
        # 0.14: the same without the flag.
        out = self.run_op("orm.search_read", args, self.admin)
        self.assertEqual(out["status"], 200, out["body"])
        self.assertSameAsOdoo(self.admin, line, ["employee_id", "unit_amount", "amount", "name"], out["body"])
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
        """The HTTP routes read HR as the reporting user (never sudo), with or without the flag."""
        self.env["styd.odoo.bridge.service"]._icp_set("styd_odoo_bridge.connector_owner_user_id",
                                                      str(self.plain.id))
        orm = self.env["styd.odoo.bridge.orm"].sudo()
        leaves = self.leave_plain | self.leave_other
        for rules in ("owner_v1", None):
            got = orm._orm_search_read("hr.leave", fields=["employee_id"], domain=[["id", "in", leaves.ids]],
                                       rules=rules)
            self.assertEqual({r["id"] for r in got["records"]},
                             self.odoo_shown(self.plain, "hr.leave", [("id", "in", leaves.ids)]))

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
        # (The public card too: first_contract_date on 15 and 16, kept for HR on hr.employee itself.)
        visible = set(self.odoo_fields(self.plain, "hr.employee")) | set(self.odoo_fields(self.plain, "hr.employee.public"))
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
        # 0.14: the same without the flag, on every HR model.
        for model in ("hr.employee", "hr.leave"):
            self.assertEqual(orm._orm_model_fields(model), orm._orm_model_fields(model, rules="owner_v1"), model)
