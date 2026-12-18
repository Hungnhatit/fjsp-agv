#!/usr/bin/env python3
"""Desktop GUI for creating validated custom FJSP–AGV instances.

Start from the project root: python tools/instance_gui.py
Requires Python's standard-library Tkinter (no third-party GUI dependency).
"""
from __future__ import annotations

import copy
import json
import math
import subprocess
import sys
import threading
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.data.custom_instance import CUSTOM_CONFIG, example, validate  # noqa: E402
from instance_editor import options as parse_options  # noqa: E402

ACTIVE_FILE = ROOT / CUSTOM_CONFIG
POLICIES = ('fixed', 'reactive', 'traffic_aware')


def pretty_time(value: float) -> str:
    """Human-friendly number formatting without changing stored numeric values."""
    return f'{value:g}'


def parse_number(text: str, name: str, *, positive=False, integer=False) -> int | float:
    try:
        if integer:
            if text.strip() != str(int(text.strip())):
                raise ValueError()
            value = int(text)
        else:
            value = float(text)
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError()
        if (positive and value <= 0) or (not positive and value < 0):
            raise ValueError()
    except (TypeError, ValueError, OverflowError) as exc:
        bound = 'greater than zero' if positive else 'nonnegative'
        suffix = 'integer' if integer else 'number'
        raise ValueError(f'{name} must be a {suffix} {bound}.') from exc
    return value


def adjust_machines(cfg: dict, new_count: int, default_distance: float = 5.0) -> list[str]:
    """Resize the machine network, optionally pruning options on deleted machines.

    Returns warnings; this operation deliberately does not silently repair an
    operation which has no remaining eligible machines.
    """
    previous = cfg['machines']
    if new_count < 1:
        raise ValueError('At least one machine is required.')
    warnings = []
    if new_count < previous:
        removed = set(f'M{i}' for i in range(new_count, previous))
        cfg['edges'] = [e for e in cfg['edges'] if e[0] not in removed and e[1] not in removed]
        for job in cfg['jobs'] + ([cfg['dynamic_job']] if cfg.get('dynamic_job') else []):
            for idx, operation in enumerate(job['operations'], 1):
                before = len(operation)
                operation[:] = [option for option in operation if option['machine'] < new_count]
                if len(operation) < before:
                    warnings.append(f"Job {job['id']}, operation {idx}: removed options on deleted machines")
    elif new_count > previous:
        for machine in range(previous, new_count):
            cfg['edges'].append(['LU', f'M{machine}', float(default_distance)])
    cfg['machines'] = new_count
    return warnings


def format_operations(job: dict) -> str:
    chunks = []
    for op in job['operations']:
        chunks.append(','.join(f"M{x['machine']}:{pretty_time(x['processing'])}" for x in op))
    return ' → '.join(chunks)


def safe_config(path: Path) -> dict:
    raw = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(raw, dict):
        raise ValueError('Root must be a JSON object.')
    return raw


def save_config(cfg: dict, path: Path) -> None:
    """Validate before atomic write; never overwrite good data with invalid input."""
    errors = validate(cfg)
    if errors:
        raise ValueError('Please correct the instance before saving:\n\n• ' + '\n• '.join(errors))
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    temporary.replace(path)


class OperationDialog(simpledialog.Dialog):
    def __init__(self, parent, options=None, machine_count=1):
        self.original = options or []
        self.machine_count = machine_count
        self.result = None
        super().__init__(parent, 'Operation — eligible machines')

    def body(self, master):
        ttk.Label(master, text='Machine:processing pairs (comma-separated)').pack(anchor='w', pady=(4, 5))
        self.text = tk.StringVar(value=','.join(
            f"M{x['machine']}:{pretty_time(x['processing'])}" for x in self.original))
        field = ttk.Entry(master, textvariable=self.text, width=43)
        field.pack(fill='x', pady=(0, 7))
        ttk.Label(master, text=f'Example: M0:5,M1:7  |  Available: M0–M{self.machine_count-1}',
                  foreground='#506579').pack(anchor='w')
        return field

    def validate(self):
        try:
            parsed = parse_options(self.text.get())
            seen = set()
            for item in parsed:
                machine = item['machine']
                duration = item['processing']
                if machine < 0 or machine >= self.machine_count:
                    raise ValueError(f'M{machine} does not exist (M0–M{self.machine_count-1}).')
                if machine in seen:
                    raise ValueError(f'M{machine} appears more than once.')
                if not math.isfinite(duration) or duration <= 0:
                    raise ValueError('All processing times must be finite and greater than 0.')
                seen.add(machine)
            self.parsed = parsed
            return True
        except ValueError as exc:
            messagebox.showerror('Invalid operation', str(exc), parent=self)
            return False

    def apply(self):
        self.result = self.parsed


class JobDialog(simpledialog.Dialog):
    """Job editor with an explicit, ordered list of flexible operations."""
    def __init__(self, parent, job=None, dynamic=False, machine_count=1):
        self.job = copy.deepcopy(job) if job else None
        self.dynamic = dynamic
        self.machine_count = machine_count
        self.operations = copy.deepcopy(job['operations']) if job else []
        self.result = None
        super().__init__(parent, 'Dynamic arrival job' if dynamic else 'Production job')

    def body(self, master):
        form = ttk.Frame(master)
        form.pack(fill='x', padx=3, pady=5)
        self.id_var = tk.StringVar(value=str(self.job['id']) if self.job else '')
        self.release_var = tk.StringVar(value=pretty_time(self.job['release']) if self.job else ('4' if self.dynamic else '0'))
        self.due_var = tk.StringVar(value=pretty_time(self.job['due']) if self.job else '20')
        entries = [('Job ID', self.id_var), ('Release time', self.release_var), ('Due date', self.due_var)]
        first = None
        for col, (title, variable) in enumerate(entries):
            ttk.Label(form, text=title).grid(row=0, column=col, sticky='w', padx=5)
            entry = ttk.Entry(form, textvariable=variable, width=15)
            entry.grid(row=1, column=col, sticky='ew', padx=5, pady=(3, 8))
            if first is None:
                first = entry
        ttk.Label(master, text='Operations (in processing order)', font=('TkDefaultFont', 10, 'bold')).pack(anchor='w', pady=(8, 3))
        self.tree = ttk.Treeview(master, columns=('number', 'alternatives'), show='headings', height=8, selectmode='browse')
        self.tree.heading('number', text='Operation')
        self.tree.heading('alternatives', text='Eligible machines / processing time')
        self.tree.column('number', width=100, anchor='center', stretch=False)
        self.tree.column('alternatives', width=400)
        self.tree.pack(fill='both', expand=True)
        self.tree.bind('<Double-1>', lambda _ev: self.edit_operation())
        actions = ttk.Frame(master)
        actions.pack(fill='x', pady=(7, 5))
        for label, callback in [('Add operation', self.add_operation), ('Edit', self.edit_operation),
                                ('Remove', self.remove_operation), ('Move up', lambda: self.move(-1)),
                                ('Move down', lambda: self.move(1))]:
            ttk.Button(actions, text=label, command=callback).pack(side='left', padx=(0, 5))
        ttk.Label(master, text='One operation can have multiple eligible machines (e.g., M0:5,M2:4).',
                  foreground='#506579').pack(anchor='w', pady=(1, 4))
        self.refresh()
        return first

    def refresh(self, selected=None):
        self.tree.delete(*self.tree.get_children())
        for idx, operation in enumerate(self.operations):
            alternatives = ', '.join(f"M{x['machine']} : {pretty_time(x['processing'])}" for x in operation)
            self.tree.insert('', 'end', iid=str(idx), values=(f'O{idx+1}', alternatives))
        if selected is not None and 0 <= selected < len(self.operations):
            self.tree.selection_set(str(selected))
            self.tree.see(str(selected))

    def selected(self):
        selected = self.tree.selection()
        return int(selected[0]) if selected else None

    def add_operation(self):
        dlg = OperationDialog(self, machine_count=self.machine_count)
        if dlg.result is not None:
            self.operations.append(dlg.result)
            self.refresh(len(self.operations)-1)

    def edit_operation(self):
        idx = self.selected()
        if idx is None:
            messagebox.showinfo('Select an operation', 'Select the operation to edit.', parent=self)
            return
        dlg = OperationDialog(self, options=self.operations[idx], machine_count=self.machine_count)
        if dlg.result is not None:
            self.operations[idx] = dlg.result
            self.refresh(idx)

    def remove_operation(self):
        idx = self.selected()
        if idx is not None:
            del self.operations[idx]
            self.refresh(min(idx, len(self.operations)-1))

    def move(self, delta):
        idx = self.selected()
        if idx is not None and 0 <= idx+delta < len(self.operations):
            self.operations[idx], self.operations[idx+delta] = self.operations[idx+delta], self.operations[idx]
            self.refresh(idx+delta)

    def validate(self):
        try:
            jid = parse_number(self.id_var.get(), 'Job ID', positive=True, integer=True)
            release = parse_number(self.release_var.get(), 'Release time')
            due = parse_number(self.due_var.get(), 'Due date')
            if self.dynamic and release <= 0:
                raise ValueError('An explicitly dynamic job must have release time > 0.')
            if not self.operations:
                raise ValueError('Add at least one operation before saving this job.')
            self.parsed = {'id': jid, 'release': float(release), 'due': float(due),
                           'operations': copy.deepcopy(self.operations)}
            return True
        except ValueError as exc:
            messagebox.showerror('Invalid job', str(exc), parent=self)
            return False

    def apply(self):
        self.result = self.parsed


class RoadDialog(simpledialog.Dialog):
    def __init__(self, parent, machines, road=None):
        self.machines = machines
        self.road = road
        self.result = None
        super().__init__(parent, 'Edit road' if road else 'Add road')

    def body(self, master):
        nodes = ['LU'] + [f'M{i}' for i in range(self.machines)]
        self.source = tk.StringVar(value=self.road[0] if self.road else 'LU')
        self.target = tk.StringVar(value=self.road[1] if self.road else 'M0')
        self.distance = tk.StringVar(value=pretty_time(self.road[2]) if self.road else '2')
        for row, (label, variable) in enumerate([('From', self.source), ('To', self.target)]):
            ttk.Label(master, text=label).grid(row=row, column=0, sticky='w', padx=5, pady=5)
            ttk.Combobox(master, textvariable=variable, values=nodes, state='readonly', width=16).grid(
                row=row, column=1, padx=5, pady=5)
        ttk.Label(master, text='Distance').grid(row=2, column=0, sticky='w', padx=5, pady=5)
        entry = ttk.Entry(master, textvariable=self.distance, width=18)
        entry.grid(row=2, column=1, padx=5, pady=5)
        ttk.Label(master, text='Undirected road; shared capacity = 1.', foreground='#506579').grid(
            row=3, column=0, columnspan=2, sticky='w', padx=5, pady=4)
        return entry

    def validate(self):
        try:
            if self.source.get() == self.target.get():
                raise ValueError('Road endpoints must be different.')
            distance = parse_number(self.distance.get(), 'Road distance', positive=True)
            self.parsed = [self.source.get(), self.target.get(), float(distance)]
            return True
        except ValueError as exc:
            messagebox.showerror('Invalid road', str(exc), parent=self)
            return False

    def apply(self):
        self.result = self.parsed


class InstanceGUI:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.cfg = safe_config(ACTIVE_FILE) if ACTIVE_FILE.exists() else example()
        self.dirty = False
        self.running = False
        self.root.title('FJSP–AGV  |  Custom Instance Editor')
        self.root.geometry('1180x790')
        self.root.minsize(900, 630)
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        self.configure_style()
        self.make_menu()
        self.make_layout()
        self.refresh_all()

    def configure_style(self):
        style = ttk.Style(self.root)
        if 'clam' in style.theme_names():
            style.theme_use('clam')
        style.configure('TNotebook.Tab', padding=(15, 8))
        style.configure('Treeview', rowheight=27)
        style.configure('Treeview.Heading', font=('TkDefaultFont', 10, 'bold'))
        style.configure('Title.TLabel', font=('TkDefaultFont', 16, 'bold'))
        style.configure('Hint.TLabel', foreground='#52667b')

    def make_menu(self):
        bar = tk.Menu(self.root)
        filemenu = tk.Menu(bar, tearoff=False)
        for label, action in [('Open JSON…', self.import_json), ('Save active instance', self.save),
                              ('Export a copy…', self.export_json), ('Reset example', self.reset_example)]:
            filemenu.add_command(label=label, command=action)
        filemenu.add_separator()
        filemenu.add_command(label='Exit', command=self.close)
        bar.add_cascade(label='File', menu=filemenu)
        run = tk.Menu(bar, tearoff=False)
        run.add_command(label='Validate instance', command=self.validate_current)
        run.add_command(label='Save and simulate', command=self.run_simulation)
        run.add_command(label='Save, simulate and replay', command=lambda: self.run_simulation(replay=True))
        bar.add_cascade(label='Simulation', menu=run)
        self.root.config(menu=bar)

    def make_layout(self):
        wrapper = ttk.Frame(self.root, padding=18)
        wrapper.pack(fill='both', expand=True)
        heading = ttk.Frame(wrapper)
        heading.pack(fill='x', pady=(0, 12))
        ttk.Label(heading, text='Custom FJSP–AGV Instance', style='Title.TLabel').pack(side='left')
        ttk.Label(heading, text='  •  Build jobs, machines, roads and arrivals visually',
                  style='Hint.TLabel').pack(side='left', padx=8)
        actions = ttk.Frame(wrapper)
        actions.pack(fill='x', pady=(0, 12))
        for label, handler in [('Open JSON', self.import_json), ('Reset example', self.reset_example),
                               ('Validate', self.validate_current), ('Save instance', self.save),
                               ('Export copy', self.export_json)]:
            ttk.Button(actions, text=label, command=handler).pack(side='left', padx=(0, 8))
        ttk.Label(actions, text='Replay policy:').pack(side='left', padx=(16, 5))
        self.policy = tk.StringVar(value='reactive')
        ttk.Combobox(actions, textvariable=self.policy, values=POLICIES, state='readonly', width=15).pack(side='left')
        ttk.Button(actions, text='Save + Run', command=self.run_simulation).pack(side='right', padx=(8, 0))
        ttk.Button(actions, text='Save + Run + Replay', command=lambda: self.run_simulation(replay=True)).pack(side='right')

        box = ttk.LabelFrame(wrapper, text='Instance settings', padding=10)
        box.pack(fill='x', pady=(0, 11))
        self.name_var = tk.StringVar()
        self.machines_var = tk.StringVar()
        self.agvs_var = tk.StringVar()
        self.scale_var = tk.StringVar()
        self.speed_var = tk.StringVar()
        fields = [('Name', self.name_var, 23), ('Machines', self.machines_var, 8),
                  ('AGVs', self.agvs_var, 8), ('Distance scale', self.scale_var, 10),
                  ('AGV speed', self.speed_var, 10)]
        for c, (label, var, width) in enumerate(fields):
            ttk.Label(box, text=label).grid(row=0, column=c, sticky='w', padx=7)
            ttk.Entry(box, textvariable=var, width=width).grid(row=1, column=c, sticky='we', padx=7, pady=(3, 7))
        ttk.Button(box, text='Apply settings', command=self.apply_settings).grid(row=1, column=len(fields), padx=9)
        ttk.Label(box, text='Machine indices are M0, M1, … ; LU is the load/unload node. New machines connect to LU automatically.',
                  style='Hint.TLabel').grid(row=2, column=0, columnspan=6, sticky='w', padx=7)

        tabs = ttk.Notebook(wrapper)
        tabs.pack(fill='both', expand=True)
        jobs_tab = ttk.Frame(tabs, padding=12)
        roads_tab = ttk.Frame(tabs, padding=12)
        guide_tab = ttk.Frame(tabs, padding=18)
        tabs.add(jobs_tab, text='Jobs & Operations')
        tabs.add(roads_tab, text='Road Network')
        tabs.add(guide_tab, text='How to use')

        ttk.Label(jobs_tab, text='Each job contains an ordered list of operations; each operation can run on multiple machines.',
                  style='Hint.TLabel').pack(anchor='w', pady=(0, 7))
        self.job_tree = ttk.Treeview(jobs_tab, columns=('id', 'kind', 'release', 'due', 'count', 'alternatives'),
                                     show='headings', selectmode='browse')
        for key, title, width in [('id','Job ID',80),('kind','Kind',115),('release','Release',85),
                                  ('due','Due',85),('count','Operations',90),('alternatives','Machine alternatives / times',540)]:
            self.job_tree.heading(key, text=title)
            self.job_tree.column(key, width=width, stretch=(key == 'alternatives'), anchor='w')
        self.job_tree.pack(fill='both', expand=True)
        self.job_tree.bind('<Double-1>', lambda _: self.edit_job())
        job_buttons = ttk.Frame(jobs_tab)
        job_buttons.pack(fill='x', pady=(10, 0))
        for title, command in [('Add normal job', lambda: self.add_job(False)),
                               ('Set dynamic arrival', lambda: self.add_job(True)),
                               ('Edit selected', self.edit_job), ('Remove selected', self.remove_job)]:
            ttk.Button(job_buttons, text=title, command=command).pack(side='left', padx=(0, 8))
        ttk.Label(jobs_tab, text='Normal jobs can also have release time > 0. A designated dynamic arrival job is optional.',
                  style='Hint.TLabel').pack(anchor='w', pady=(10, 0))

        ttk.Label(roads_tab, text='Undirected roads. Each edge has capacity one (shared by AGVs in both directions).',
                  style='Hint.TLabel').pack(anchor='w', pady=(0, 7))
        self.road_tree = ttk.Treeview(roads_tab, columns=('from', 'to', 'distance'),
                                     show='headings', selectmode='browse')
        for col, title in [('from','From node'), ('to','To node'), ('distance','Distance')]:
            self.road_tree.heading(col, text=title)
            self.road_tree.column(col, width=180, stretch=True)
        self.road_tree.pack(fill='both', expand=True)
        self.road_tree.bind('<Double-1>', lambda _: self.edit_road())
        road_buttons = ttk.Frame(roads_tab)
        road_buttons.pack(fill='x', pady=(10, 0))
        for title, command in [('Add road', self.add_road), ('Edit selected', self.edit_road),
                               ('Remove selected', self.remove_road)]:
            ttk.Button(road_buttons, text=title, command=command).pack(side='left', padx=(0, 8))
        ttk.Label(roads_tab, text='All machines must be reachable from LU. Validation will identify any disconnected machine.',
                  style='Hint.TLabel').pack(anchor='w', pady=(10, 0))

        guide = ('1. Choose machines and AGVs, then click “Apply settings”.\n\n'
                 '2. Under Jobs & Operations, add a job (or set a dynamic arrival).\n'
                 '   In the job dialog, click “Add operation” for every processing step.\n'
                 '   For each operation enter alternatives like M0:5,M1:7.\n\n'
                 '3. Under Road Network, add/edit edges between LU and machine nodes.\n\n'
                 '4. Validate, then Save instance (data/custom_instance.json).\n\n'
                 '5. “Save + Run” regenerates the Custom results for all three policies.\n'
                 '   “Save + Run + Replay” additionally opens the Pygame viewer.\n\n'
                 '   Export copy saves a separate reproducible JSON snapshot.\n'
                 '   The project always simulates the ACTIVE data/custom_instance.json,\n'
                 '   even if you opened a different JSON file to edit.\n\n'
                 'Gantt rows: AGV / Vehicle rows at TOP, Machines below (paper Figure 6 order).')
        ttk.Label(guide_tab, text=guide, justify='left', anchor='nw', font=('TkDefaultFont', 11)).pack(anchor='nw')
        self.status = tk.StringVar(value='Ready')
        ttk.Label(wrapper, textvariable=self.status, style='Hint.TLabel').pack(anchor='w', pady=(10, 0))

    def refresh_all(self):
        self.name_var.set(str(self.cfg.get('name', 'custom_instance')))
        for var, key in [(self.machines_var, 'machines'), (self.agvs_var, 'agvs'),
                         (self.scale_var, 'distance_scale'), (self.speed_var, 'speed')]:
            var.set(str(self.cfg.get(key, 1)))
        self.refresh_jobs()
        self.refresh_roads()
        self.update_title()

    def update_title(self):
        self.root.title(f'FJSP–AGV | Custom Instance Editor' + ('  •  unsaved changes' if self.dirty else ''))

    def mark_dirty(self, message='Modified — remember to validate and save.'):
        self.dirty = True
        self.update_title()
        self.status.set(message)

    def refresh_jobs(self):
        self.job_tree.delete(*self.job_tree.get_children())
        for idx, job in enumerate(self.cfg.get('jobs', [])):
            self.job_tree.insert('', 'end', iid=f'normal_{idx}', values=(job['id'], 'Normal',
                pretty_time(job['release']), pretty_time(job['due']), len(job['operations']), format_operations(job)))
        dyn = self.cfg.get('dynamic_job')
        if dyn:
            self.job_tree.insert('', 'end', iid='dynamic', values=(dyn['id'], 'Dynamic arrival',
                pretty_time(dyn['release']), pretty_time(dyn['due']), len(dyn['operations']), format_operations(dyn)))

    def refresh_roads(self):
        self.road_tree.delete(*self.road_tree.get_children())
        for i, (a, b, distance) in enumerate(self.cfg.get('edges', [])):
            self.road_tree.insert('', 'end', iid=str(i), values=(a, b, pretty_time(distance)))

    def apply_settings(self, quiet=False):
        try:
            name = self.name_var.get().strip()
            if not name:
                raise ValueError('Instance name cannot be empty.')
            machines = parse_number(self.machines_var.get(), 'Machines', positive=True, integer=True)
            agvs = parse_number(self.agvs_var.get(), 'AGVs', positive=True, integer=True)
            scale = parse_number(self.scale_var.get(), 'Distance scale', positive=True)
            speed = parse_number(self.speed_var.get(), 'AGV speed', positive=True)
            warnings = []
            previous_machines = self.cfg['machines']
            if machines < previous_machines:
                if not messagebox.askyesno('Remove machines?',
                        'Deleting machines removes their road connections and operation alternatives.\n'
                        'Operations without any remaining alternatives must be repaired before saving. Continue?',
                        parent=self.root):
                    return False
            warnings = adjust_machines(self.cfg, machines)
            changed = (machines != previous_machines or str(self.cfg.get('name')) != name or self.cfg['agvs'] != agvs or
                       float(self.cfg.get('distance_scale', 1)) != scale or
                       float(self.cfg.get('speed', 1)) != speed or bool(warnings))
            self.cfg.update(name=name, agvs=agvs, distance_scale=float(scale), speed=float(speed))
            self.refresh_jobs()
            self.refresh_roads()
            if changed:
                self.mark_dirty()
            if warnings:
                messagebox.showwarning('Operation alternatives changed', '\n'.join(warnings), parent=self.root)
            elif not quiet:
                self.status.set('Settings applied. Validate and save when ready.')
            return True
        except ValueError as exc:
            messagebox.showerror('Invalid settings', str(exc), parent=self.root)
            return False

    def selected_job(self):
        value = self.job_tree.selection()
        if not value:
            return None
        token = value[0]
        return ('dynamic', None) if token == 'dynamic' else ('normal', int(token.split('_')[1]))

    def add_job(self, dynamic):
        if not self.apply_settings(quiet=True):
            return
        old = self.cfg.get('dynamic_job') if dynamic else None
        dlg = JobDialog(self.root, job=old, dynamic=dynamic, machine_count=self.cfg['machines'])
        if dlg.result is None:
            return
        others = self.cfg['jobs'] + ([self.cfg['dynamic_job']] if self.cfg.get('dynamic_job') and not dynamic else [])
        if any(j['id'] == dlg.result['id'] for j in others):
            messagebox.showerror('Duplicate job ID', f"Job {dlg.result['id']} already exists.", parent=self.root)
            return
        if dynamic:
            self.cfg['dynamic_job'] = dlg.result
        else:
            self.cfg['jobs'].append(dlg.result)
        self.mark_dirty(f"Job {dlg.result['id']} added/updated.")
        self.refresh_jobs()

    def edit_job(self):
        selection = self.selected_job()
        if selection is None:
            messagebox.showinfo('Select a job', 'Choose a job in the list first.', parent=self.root)
            return
        if not self.apply_settings(quiet=True):
            return
        kind, idx = selection
        original = self.cfg['dynamic_job'] if kind == 'dynamic' else self.cfg['jobs'][idx]
        dlg = JobDialog(self.root, job=original, dynamic=(kind == 'dynamic'), machine_count=self.cfg['machines'])
        if dlg.result is None:
            return
        all_jobs = self.cfg['jobs'] + ([self.cfg['dynamic_job']] if self.cfg.get('dynamic_job') else [])
        if any(j['id'] == dlg.result['id'] and j is not original for j in all_jobs):
            messagebox.showerror('Duplicate job ID', f"Job {dlg.result['id']} already exists.", parent=self.root)
            return
        if kind == 'dynamic':
            self.cfg['dynamic_job'] = dlg.result
        else:
            self.cfg['jobs'][idx] = dlg.result
        self.mark_dirty('Job updated.')
        self.refresh_jobs()

    def remove_job(self):
        selected = self.selected_job()
        if selected is None:
            return
        kind, idx = selected
        job = self.cfg['dynamic_job'] if kind == 'dynamic' else self.cfg['jobs'][idx]
        if messagebox.askyesno('Remove job', f"Remove job J{job['id']}?", parent=self.root):
            if kind == 'dynamic':
                self.cfg['dynamic_job'] = None
            else:
                del self.cfg['jobs'][idx]
            self.mark_dirty('Job removed.')
            self.refresh_jobs()

    def selected_road(self):
        row = self.road_tree.selection()
        return int(row[0]) if row else None

    def add_road(self):
        if not self.apply_settings(quiet=True):
            return
        dlg = RoadDialog(self.root, self.cfg['machines'])
        if dlg.result:
            self.set_road(dlg.result)

    def edit_road(self):
        idx = self.selected_road()
        if idx is None:
            messagebox.showinfo('Select a road', 'Choose a road in the list first.', parent=self.root)
            return
        dlg = RoadDialog(self.root, self.cfg['machines'], road=self.cfg['edges'][idx])
        if dlg.result:
            self.set_road(dlg.result, original_index=idx)

    def set_road(self, road, original_index=None):
        for i, existing in enumerate(self.cfg['edges']):
            if i != original_index and set(existing[:2]) == set(road[:2]):
                messagebox.showerror('Duplicate road', f'Road {road[0]}–{road[1]} already exists.', parent=self.root)
                return
        if original_index is None:
            self.cfg['edges'].append(road)
        else:
            self.cfg['edges'][original_index] = road
        self.mark_dirty('Road added/updated.')
        self.refresh_roads()

    def remove_road(self):
        idx = self.selected_road()
        if idx is None:
            return
        road = self.cfg['edges'][idx]
        if messagebox.askyesno('Remove road', f'Remove road {road[0]}–{road[1]}?', parent=self.root):
            del self.cfg['edges'][idx]
            self.mark_dirty('Road removed — check connectivity before saving.')
            self.refresh_roads()

    def valid_snapshot(self):
        if not self.apply_settings(quiet=True):
            return None
        errors = validate(self.cfg)
        if errors:
            messagebox.showerror('Instance validation failed', '\n'.join(f'• {x}' for x in errors),
                                 parent=self.root)
            self.status.set(f'Validation failed — {len(errors)} issue(s).')
            return None
        return copy.deepcopy(self.cfg)

    def validate_current(self):
        if self.valid_snapshot() is not None:
            messagebox.showinfo('Validation passed',
                f"PASS: {len(self.cfg['jobs']) + int(self.cfg.get('dynamic_job') is not None)} jobs, "
                f"{self.cfg['machines']} machines, {self.cfg['agvs']} AGVs, "
                f"{len(self.cfg['edges'])} roads.", parent=self.root)
            self.status.set('PASS: custom instance is valid.')

    def save(self):
        snapshot = self.valid_snapshot()
        if snapshot is None:
            return False
        try:
            save_config(snapshot, ACTIVE_FILE)
            self.dirty = False
            self.update_title()
            self.status.set(f'Saved active configuration: {ACTIVE_FILE}')
            return True
        except (ValueError, OSError) as exc:
            messagebox.showerror('Save failed', str(exc), parent=self.root)
            return False

    def import_json(self):
        if self.dirty and not messagebox.askyesno('Discard changes?', 'Discard current unsaved changes?', parent=self.root):
            return
        filename = filedialog.askopenfilename(parent=self.root, title='Import a custom instance',
                                              filetypes=[('JSON files', '*.json'), ('All files', '*.*')])
        if not filename:
            return
        try:
            candidate = safe_config(Path(filename))
            errors = validate(candidate)
            if errors:
                raise ValueError('Imported configuration is invalid:\n' + '\n'.join(errors))
            self.cfg = candidate
            self.dirty = True
            self.refresh_all()
            self.status.set(f'Imported {filename}. Save to activate it for simulation.')
        except (ValueError, OSError) as exc:
            messagebox.showerror('Import failed', str(exc), parent=self.root)

    def export_json(self):
        snapshot = self.valid_snapshot()
        if snapshot is None:
            return
        filename = filedialog.asksaveasfilename(parent=self.root, title='Export configuration snapshot',
            defaultextension='.json', initialfile=f"{snapshot.get('name','custom')}.json",
            filetypes=[('JSON files', '*.json')])
        if filename:
            try:
                save_config(snapshot, Path(filename))
                self.status.set(f'Exported JSON snapshot: {filename}')
            except (ValueError, OSError) as exc:
                messagebox.showerror('Export failed', str(exc), parent=self.root)

    def reset_example(self):
        if not messagebox.askyesno('Reset instance', 'Replace the current draft with the provided example?\n'
                                     'The active JSON is not overwritten until you save.', parent=self.root):
            return
        self.cfg = example()
        self.dirty = True
        self.refresh_all()
        self.status.set('Example loaded as draft. Click Save to activate.')

    def run_simulation(self, replay=False):
        if self.running or not self.save():
            return
        self.running = True
        self.status.set('Running all three Custom policies…')
        command = [sys.executable, 'main.py', '--case', 'custom']
        def work():
            try:
                p = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
                output = (p.stdout or '') + ('\n' + p.stderr if p.stderr else '')
                outcome = (p.returncode, output)
            except OSError as exc:
                outcome = (1, str(exc))
            try:
                self.root.after(0, lambda: self.done_simulation(outcome, replay))
            except (RuntimeError, tk.TclError):
                pass  # GUI may have already closed
        threading.Thread(target=work, daemon=True).start()

    def done_simulation(self, outcome, replay):
        self.running = False
        code, output = outcome
        self.status.set('PASS: simulation completed.' if code == 0 else 'Simulation failed — inspect log.')
        viewer = tk.Toplevel(self.root)
        viewer.title('Custom Simulation — output')
        viewer.geometry('940x580')
        ttk.Label(viewer, text='Simulation output' + (' — PASS' if code == 0 else ' — FAILED'),
                  font=('TkDefaultFont', 13, 'bold')).pack(anchor='w', padx=12, pady=10)
        log = ScrolledText(viewer, wrap='none', font=('Courier', 10))
        log.pack(fill='both', expand=True, padx=12, pady=(0, 10))
        log.insert('1.0', output or '(No output)')
        log.configure(state='disabled')
        ttk.Button(viewer, text='Close', command=viewer.destroy).pack(anchor='e', padx=12, pady=(0, 10))
        if code == 0 and replay:
            try:
                subprocess.Popen([sys.executable, 'tools/pygame_simulator.py',
                                  '--case', 'custom', '--policy', self.policy.get()], cwd=ROOT)
                self.status.set(f'PASS: replaying Custom ({self.policy.get()}) in Pygame.')
            except OSError as exc:
                messagebox.showerror('Replay failed', str(exc), parent=self.root)

    def close(self):
        if self.running:
            messagebox.showinfo('Simulation in progress',
                'The current simulation is still running. Close the editor after the run finishes.', parent=self.root)
            return
        if self.dirty and not messagebox.askyesno('Unsaved changes',
            'Exit without saving the current instance?', parent=self.root):
            return
        self.root.destroy()


def main() -> int:
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        print('Cannot open Tkinter GUI:', exc, file=sys.stderr)
        print('Run on a desktop session, or use: python tools/instance_editor.py', file=sys.stderr)
        return 2
    try:
        InstanceGUI(root)
    except (ValueError, OSError, KeyError) as exc:
        messagebox.showerror('Cannot open active instance',
            f'{exc}\n\nUse the CLI editor to repair the file or rename it to restore the example.', parent=root)
        root.destroy()
        return 2
    root.mainloop()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
