"""Isolated Tk integration checks. Run with .venv/Scripts/python tools/check_ui_updates.py."""
import os
from pathlib import Path
from statistics import median
import tempfile
from time import perf_counter
import tkinter as tk
import unittest
from unittest.mock import patch
from datetime import date, timedelta

from time_life_flow.store import Store
from time_life_flow.display import Display
from time_life_flow import ui


class Updates(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "test.sqlite3")
        self.addCleanup(self.store.db.close)
        self.store.register("Test", "test@example.com", "TestPassword123")
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        self.errors = []
        self.root.report_callback_exception = lambda *args: self.errors.append(args)
        self.app = ui.App(self.root, self.store, Path("missing.ico"))
        self.app.signed_in = True
        self.app.mode = "День"
        self.today = date.today()
        self.store.change_tasks([(None, dict(title=f"Entry {i}", day=str(self.today), start="09:00", end="10:00",
                                            category="Учёба", note="", status="open", entry_type="event"))
                                 for i in range(36)])
        self.app.render()
        self.root.update()

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def test_display_change_fits_window_and_preserves_modal(self):
        displays = (
            (Display(1920, 1040, 96), 1.0),
            (Display(1920, 1040, 120), 1.25),
            (Display(1920, 1040, 144), 1040 / 710),
            (Display(1366, 728, 120), 728 / 710),
            (Display(3840, 2080, 192), 2.0),
        )
        for display, expected in displays:
            with self.subTest(display=display):
                self.assertAlmostEqual(display.scale, expected)
                width, height = display.window_size()
                self.assertLessEqual(width + display.pixels(24), display.width)
                self.assertLessEqual(height + display.pixels(60), display.height)
                self.assertGreaterEqual(height, display.pixels(650))

        board = self.app._workspace
        dialog = ui.Form(self.root, "Test", lambda _: None)
        draft = dialog.field("draft", "Draft", "Unsaved text")
        self.root.update()
        previous = self.app.display
        simulated = Display(1366, 690, 120) if previous.scale >= 1 else Display(1920, 1040, 120)
        with patch.object(self.app.display_reader, "read", return_value=simulated):
            self.root.after_cancel(self.app._display_timer)
            self.app.check_display()
            self.assertEqual(draft.get(), "Unsaved text")
            self.assertEqual(self.app.display, previous)
            dialog.window.destroy()
            self.root.after_cancel(self.app._display_timer)
            self.app.check_display()
            self.root.update()
        self.assertEqual(self.app.display, simulated)
        self.assertAlmostEqual(float(self.root.tk.call("tk", "scaling")), simulated.scale * 96 / 72, delta=.04)
        self.assertEqual(self.root.minsize(), (simulated.pixels(900), simulated.pixels(650)))
        self.assertEqual(int(self.app._workspace.place_info()["x"]), simulated.pixels(198))
        self.assertFalse(board.winfo_exists())

    def test_status_modes_and_latest_record(self):
        measurements = []
        for mode in ("День", "Неделя", "Месяц"):
            self.app.set_mode(mode)
            self.root.update()
            workspace = self.app._workspace
            card = self.app._cards[(False, 1)][0]
            other = self.app._cards[(False, 2)][0]
            unchanged_items = other.find_all()
            for state in ("done", "partial", "missed", "cancelled", "open"):
                self.store.change_tasks([(1, ui.state_fields(state))])
                before = perf_counter()
                self.app.render()
                self.root.update_idletasks()
                measurements.append((perf_counter()-before)*1000)
                self.assertIs(self.app._workspace, workspace)
                self.assertIs(self.app._cards[(False, 1)][0], card)
                self.assertEqual(ui.entry_state(card.record), state)
                self.assertEqual(other.find_all(), unchanged_items)
            self.store.change_tasks([(1, {"title": "Updated", "location": "Room 1"})])
            self.app.render()
            self.assertEqual(card.record["title"], "Updated")
            with patch.object(self.app, "task_form") as edit:
                card.event_generate("<Button-1>", x=60, y=10)
                if card.winfo_ismapped():
                    self.assertEqual(edit.call_args.args[0]["title"], "Updated")
        print(f"In-place refresh median: {median(measurements):.1f} ms ({len(measurements)} updates)")
        rebuilds = []
        for _ in range(3):
            before = perf_counter()
            self.app.clear()
            self.app.render()
            self.root.update_idletasks()
            rebuilds.append((perf_counter()-before)*1000)
        print(f"Full rebuild comparison median: {median(rebuilds):.1f} ms")

    def test_scroll_membership_undo_resize_theme(self):
        board = self.app._scroll
        board.yview_moveto(.5)
        self.root.update()
        position = board.yview()[0]
        self.store.change_tasks([(1, ui.state_fields("done"))])
        self.app.render()
        self.root.update()
        self.assertIs(self.app._scroll, board)
        self.assertAlmostEqual(board.yview()[0], position, places=3)
        sidebar = self.app.sidebar_avatar
        self.store.change_tasks([(1, {"day": str(self.today+timedelta(days=1))})])
        self.app.render()
        self.root.update()
        self.assertNotIn((False, 1), self.app._cards)
        self.assertIs(self.app.sidebar_avatar, sidebar)
        self.store.undo_task()
        self.app.render()
        self.root.update()
        self.assertIn((False, 1), self.app._cards)
        for size in ("900x650", "1400x900", "1100x720"):
            self.root.geometry(size)
            self.root.update()
            self.assertGreater(self.app._workspace.winfo_width(), 600)
        for _ in range(2):
            self.app.toggle_theme()
            self.root.update()
        self.app.show_timeline = True
        self.app.render()
        self.root.update()
        self.app.show_timeline = False
        self.app.render()
        self.root.update()
        self.assertLessEqual(len(self.root._image_cache), 96)

    def test_real_status_form_and_budget(self):
        original = ui.Form
        forms = []
        def capture(*args, **kwargs):
            form = original(*args, **kwargs)
            forms.append(form)
            return form
        workspace = self.app._workspace
        with patch.object(ui, "Form", capture):
            self.app.mark_entry(self.store.tasks(self.today, self.today)[0])
            self.root.update()
            forms[-1].fields["status"].set(ui.TASK_STATES["partial"])
            forms[-1].submit()
            self.root.update()
        self.assertFalse(forms[-1].window.winfo_exists())
        self.assertIs(self.app._workspace, workspace)
        self.assertEqual(ui.entry_state(self.app._cards[(False, 1)][0].record), "partial")
        self.app.select_section("Бюджет")
        self.assertIsNone(self.app._budget_tree)
        self.app.toggle_budget_visibility()
        self.root.update()
        workspace, tree = self.app._workspace, self.app._budget_tree
        self.store.save_operation(("Purchase", "expense", "Food", str(self.today), 10000,
                                   str(self.today), 10000, "posted"))
        self.app.render()
        self.root.update()
        self.assertIs(self.app._workspace, workspace)
        self.assertIs(self.app._budget_tree, tree)
        self.assertEqual(len(tree.get_children()), 1)
        key = tree.get_children()[0]
        tree.selection_set(key)
        self.store.save_operation(("Corrected", "expense", "Food", str(self.today), 10000,
                                   str(self.today), 8000, "posted"), int(key))
        self.app.render()
        self.root.update()
        self.assertEqual(tree.item(key, "values")[1], "Corrected")
        self.assertEqual(tree.selection(), (key,))

    def test_budget_templates_and_delete_reconciled_operation(self):
        self.app.select_section("Бюджет")
        self.assertIsNone(self.app._budget_tree)
        self.app.toggle_budget_visibility()
        self.root.update()
        day = str(self.today)
        self.store.save_operation(("Transport", "expense", "Travel", day, 15000, day, 15000, "posted"))
        self.store.reconcile_balance(100000)
        original = self.store.operations(day, day)[0]
        forms = []
        make_form = ui.Form

        def capture(*args, **kwargs):
            form = make_form(*args, **kwargs)
            forms.append(form)
            return form

        def widgets(parent, kind):
            for child in parent.winfo_children():
                if isinstance(child, kind):
                    yield child
                yield from widgets(child, kind)

        def click(parent, title):
            next(item for item in widgets(parent, ui.Action) if item.title == title).invoke()
            self.root.update()

        with patch.object(ui, "Form", capture):
            self.app.operation_form(original)
            self.root.update()
            self.assertTrue(next(widgets(forms[-1].body, ui.ttk.Radiobutton)).winfo_ismapped())
            click(forms[-1].window, "В шаблоны")
            forms[-1].submit()
            self.assertFalse(forms[-1].window.winfo_exists())
            forms[-2].window.destroy()
            self.app.operation_templates()
            self.root.update()
            template_form = forms[-1]
            tree = next(widgets(template_form.body, ui.ttk.Treeview))
            search = next(widgets(template_form.body, ui.ttk.Entry))
            search.insert(0, "missing")
            self.assertFalse(tree.get_children())
            search.delete(0, "end")
            self.assertEqual(tree.item(tree.selection()[0], "values")[0], "Transport")
            click(template_form.window, "Использовать")
            form = forms[-1]
            self.assertEqual(form.fields["title"].get(), "Transport")
            self.assertEqual(form.fields["day"].get(), day)
            self.assertEqual(form.fields["status"].get(), ui.OP_STATES["planned"])
            form.window.destroy()

            self.app.render()
            budget = self.app._budget_tree
            key = str(original["id"])
            budget.selection_set(key)
            with patch.object(ui, "notice", return_value=False):
                click(self.app._workspace, "Удалить")
            self.assertTrue(budget.exists(key))
            with patch.object(ui, "notice", return_value=True):
                click(self.app._workspace, "Удалить")
            self.assertFalse(budget.exists(key))
            self.assertEqual(self.store.balance_at(self.today), 115000)
            self.store.save_operation(("Other", "expense", "Travel", day, 5000, day, 5000, "posted"), included=True)
            self.assertGreater(self.store.operations(day, day)[0]["id"], int(key))
            self.assertEqual(self.store.balance_at(self.today), 115000)
            self.app.operation_templates()
            with patch.object(ui, "notice", return_value=True):
                click(forms[-1].window, "Удалить шаблон")
            self.assertFalse(self.store.templates("operation"))
            self.assertEqual(len(self.store.operations(day, day)), 1)

    def test_budget_save_outside_period_and_reload_history(self):
        forms = []
        make_form = ui.Form

        def capture(*args, **kwargs):
            form = make_form(*args, **kwargs)
            forms.append(form)
            return form

        past = self.today - timedelta(days=45)
        self.app.select_section("Бюджет")
        self.assertIsNone(self.app._budget_tree)
        self.app.toggle_budget_visibility()
        self.app.set_mode("День")
        self.root.update()
        with patch.object(ui, "Form", capture):
            def save_for(day):
                self.app.new_item()
                self.root.update()
                form = forms[-1]
                form.fields["title"].set("Saved operation")
                form.fields["amount"].set("500")
                form.fields["day"].set(str(day))
                form.fields["status"].set(ui.OP_STATES["posted"])
                form.submit()
                self.root.update()
                self.assertFalse(form.window.winfo_exists(), form.error.cget("text") if form.window.winfo_exists() else "")
                self.assertIsNone(self.root.grab_current())

            save_for(past)
            self.assertEqual(self.app.day, self.today)
            self.assertEqual(len(self.app._budget_tree.get_children()), 1)
            self.app.budget_all_operations = False
            self.app.render()
            self.assertFalse(self.app._budget_tree.get_children())
            save_for(past - timedelta(days=1))
            self.assertEqual(self.app.day, past - timedelta(days=1))
            self.assertEqual(len(self.app._budget_tree.get_children()), 1)
            self.app.jump()
            self.root.update()
            forms[-1].fields["day"].set(str(self.today))
            forms[-1].submit()
            self.assertFalse(forms[-1].window.winfo_exists())

        reopened = Store(self.store.path)
        try:
            self.assertEqual(len(reopened.operations()), 2)
            self.app.store = reopened
            self.app.budget_all_operations = True
            self.app.clear()
            self.app.render()
            self.root.update()
            self.assertEqual(len(self.app._budget_tree.get_children()), 2)
        finally:
            self.app.store = self.store
            reopened.db.close()

    def test_budget_charts_sort_and_profile_restart(self):
        today = self.today
        tomorrow = today + timedelta(days=1)
        self.store.reconcile_balance(100000)
        def expense(title, amount, planned):
            day = str(tomorrow if planned else today)
            return (title, "expense", "Еда", day, amount, None if planned else day,
                    None if planned else amount, "planned" if planned else "posted")
        self.store.save_operation(expense("А", 1000, False))
        self.store.save_operation(expense("Б", 2000, True))
        self.app.select_section("Бюджет")
        self.assertIsNone(self.app._budget_tree)
        self.app.toggle_budget_visibility()
        self.root.update()
        charts = next(widget for widget in self.app._workspace.winfo_children()
                      if isinstance(widget, ui.BudgetCharts))
        self.assertEqual(charts.data[2], [("Еда", 1000)])
        actual, forecast, _ = self.store.chart_data(today, tomorrow, today)
        self.assertEqual(actual[-1][1], 99000)
        self.assertEqual(forecast[-1][1], 97000)
        self.store.save_operation(expense("Б", 2000, False), 2)
        self.app.render()
        self.assertEqual(charts.data[2], [("Еда", 3000)])
        self.assertEqual(self.store.chart_data(today, tomorrow, today)[1][-1][1], 97000)
        tree = self.app._budget_tree
        command = tree.heading("amount", "command")
        tree.tk.call(command)
        self.assertEqual(tree.get_children(), ("2", "1"))
        tree.tk.call(command)
        self.assertEqual(tree.get_children(), ("1", "2"))
        self.store.remember_login()
        reopened = Store(self.store.path)
        root = tk.Tk()
        try:
            restored = ui.App(root, reopened, Path("missing.ico"))
            root.update()
            self.assertEqual(restored.section, "Бюджет")
            self.assertEqual(restored.budget_sort, "amount")
            self.assertTrue(restored.budget_desc)
            self.assertIsNone(restored._budget_tree)
            restored.toggle_budget_visibility()
            self.assertEqual(restored._budget_tree.get_children(), ("1", "2"))
        finally:
            root.destroy()
            reopened.db.close()

    @unittest.skipUnless(os.name == "nt", "Windows window manager")
    def test_native_window_restore(self):
        self.root.state("zoomed")
        self.root.update()
        self.assertEqual(self.root.state(), "zoomed")
        self.root.state("normal")
        width, height = (self.app.display.pixels(size) for size in (1000, 700))
        self.root.geometry(f"{width}x{height}+20+20")
        self.root.update()
        self.assertEqual(self.root.resizable(), (1, 1))
        self.assertEqual(self.root.winfo_width(), width)

    @unittest.skipUnless(os.name == "nt", "Windows entry point")
    def test_entry_point_maximized(self):
        from time_life_flow import main
        inspected = []
        def inspect_window(root):
            try:
                root.update()
                inspected.append(root.state())
                self.assertEqual(root.state(), "zoomed")
                self.assertEqual(root.resizable(), (1, 1))
            finally:
                root.destroy()
        with patch.dict(os.environ, {"LOCALAPPDATA": self.temp.name}), patch.object(tk.Tk, "mainloop", inspect_window):
            main()
        self.assertEqual(inspected, ["zoomed"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
