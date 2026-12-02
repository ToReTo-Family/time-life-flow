"""Widget checks for multiline descriptions, without screenshots or user data."""
import tkinter as tk
from time_life_flow.ui import Form

root = tk.Tk()
root.withdraw()
saved = []
form = Form(root, 'Test', lambda values: saved.append(values))
editor = form.description('note', 'Описание', 'Первая строка\nВторая строка')
root.update()
assert form.fields['note'].get() == 'Первая строка\nВторая строка'
form.fields['note'].set('Шаблон\nПрактика')
root.update()
assert editor.get('1.0', 'end-1c') == 'Шаблон\nПрактика'
editor.insert('end', '\nРезультат')
root.update()
assert form.fields['note'].get().endswith('\nРезультат')
form.submit()
assert saved == [{'note': 'Шаблон\nПрактика\nРезультат'}]
root.update()
root.destroy()
print('PASS: multiline load, template update, editing, submit and destroy')
