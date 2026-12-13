"""Go Notes. Read-only replay and live 19x19 prompting experiments."""
import json
import os
from pathlib import Path
from datetime import datetime
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from gonotes import engine, experiment
from gonotes.chart import EloChart, LEVELS
from gonotes.rules import Game, COLUMNS, result_text
from gonotes.records import read_record

BASE = Path(__file__).resolve().parent
HOME = Path(os.getenv("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "GoNotes"
RUNS = HOME / "runs"
STUDY_TIERS = ("Very weak", "Weak", "Medium", "Strong")
MODES = {"direct": "Direct", "note": "Note", "rag": "RAG"}
PAPER, INK, MUTED, LINE = "#f5f5ef", "#172f2b", "#596e67", "#d9dfd6"
JADE, RED, PALE = "#126451", "#bd4829", "#e0efe7"
FONT = "Segoe UI"
WIDTH, HEIGHT = 1056, 776


def position(moves):
    game = Game(19, 7.5, allow_pass=False)
    for color, coordinate in moves:
        if game.to_move != color:
            raise ValueError("Unexpected move order")
        game.play(coordinate)
    return game


class App:
    def __init__(self, root):
        self.root = root
        self.scale = min(1.1, (root.winfo_screenwidth()-42)/WIDTH,
                         (root.winfo_screenheight()-106)/HEIGHT)
        self.p = lambda x: round(x*self.scale)
        root.title("Go Notes   ·   19×19 Go Prompt Study")
        root.resizable(False, False)
        root.configure(bg=PAPER)
        self.c = tk.Canvas(root, width=self.p(WIDTH), height=self.p(HEIGHT),
                           highlightthickness=0, bg=PAPER)
        self.c.pack()
        self.icon = tk.PhotoImage(file=str(BASE/"gonotes"/"icon.png"))
        root.iconphoto(True, self.icon)
        self.notes = tk.Text(root, bd=0, padx=0, pady=0, bg="white", wrap="word",
                             highlightthickness=0, cursor="arrow", fg=INK,
                             font=self.font(14, family="Segoe UI"), spacing2=self.p(2))
        self.notes.tag_configure("source", foreground=JADE, font=self.font(14, True))
        self.notes.tag_configure("body", spacing1=self.p(3),spacing3=self.p(6))
        self.notes.tag_configure("current", foreground=RED, font=self.font(14, True))
        self.notes.tag_configure("context", foreground=MUTED, font=self.font(13), spacing3=self.p(8))
        self.notes.tag_configure("jump", foreground=JADE, underline=True, font=self.font(14, True))
        self.notes.tag_bind("jump", "<Button-1>", lambda e: self.seek(self.source))
        self.notes.tag_bind("jump", "<Enter>", lambda e: self.notes.configure(cursor="hand2"))
        self.notes.tag_bind("jump", "<Leave>", lambda e: self.notes.configure(cursor="arrow"))
        self.scroll = ttk.Scrollbar(root, command=self.notes.yview)
        self.notes.configure(yscrollcommand=self.on_scroll)
        self.study = json.loads((BASE/"gonotes"/"study.json").read_text(encoding="utf8"))
        self.timer = self.stop = self.source = None
        self.busy = self.drag = False
        self.speed = 1
        self.folder = None
        self.message = ""
        self.c.bind("<Button-1>", self.click)
        self.c.bind("<Motion>", self.hover)
        self.c.bind("<B1-Motion>", self.track)
        self.c.bind("<ButtonRelease-1>", self.release)
        for key, action in (("Left", lambda: self.seek(self.ply-1)), ("Right", lambda: self.seek(self.ply+1)),
                            ("Home", lambda: self.seek(0)), ("End", lambda: self.seek(self.total)),
                            ("space", self.toggle)):
            root.bind("<"+key+">", lambda event, fn=action: fn())
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.choose("rag", "Weak", 27)

    @property
    def total(self):
        return len(self.record["moves"])

    def font(self, size, bold=False, family=FONT):
        return (family, -max(10, self.p(size)), "bold" if bold else "normal")

    def text(self, x, y, text, size=14, color=INK, bold=False, anchor="w", family=FONT):
        self.c.create_text(self.p(x), self.p(y), text=text, fill=color, anchor=anchor,
                           font=self.font(size, bold, family))

    def rect(self, x, y, w, h, color, r=0):
        x1, y1, x2, y2, r = map(self.p, (x, y, x+w, y+h, r))
        if not r:
            return self.c.create_rectangle(x1, y1, x2, y2, fill=color, outline="")
        return self.c.create_polygon(x1+r,y1,x2-r,y1,x2,y1,x2,y1+r,x2,y2-r,x2,y2,
                                     x2-r,y2,x1+r,y2,x1,y2,x1,y2-r,x1,y1+r,x1,y1,
                                     smooth=True, splinesteps=16, fill=color, outline="")

    def dot(self, x, y, r, fill, outline="", width=1):
        self.c.create_oval(*(self.p(k) for k in (x-r,y-r,x+r,y+r)), fill=fill,
                           outline=outline, width=max(1,self.p(width)))

    def button(self, x, y, w, h, label, action, style="", disabled=False, size=14):
        bg, fg = {"active": (JADE,"white"), "light": (PALE,JADE), "paper": (PAPER,INK),
                  "warn": ("#f8e7db",RED), "plain": ("", MUTED)}.get(style, ("white",INK))
        if disabled:
            fg = "#969e98"
        if bg:
            self.rect(x, y, w, h, bg, 9)
        self.text(x+w/2, y+h/2, label, size, fg, style!="plain", "center")
        if not disabled:
            self.actions.append((x,y,x+w,y+h,action))

    def hit(self, event):
        x, y = event.x/self.scale, event.y/self.scale
        return next((fn for l,t,r,b,fn in self.actions if l<=x<=r and t<=y<=b), None)

    def hover(self, event):
        self.c.configure(cursor="hand2" if self.hit(event) or self.on_track(event) else "")

    def click(self, event):
        self.root.focus_set()
        if self.on_track(event):
            self.drag = True
            self.track(event)
        else:
            fn = self.hit(event)
            if fn:
                fn()

    def on_track(self, event):
        return (not self.busy and self.p(175) <= event.x <= self.p(498)
                and self.p(694) <= event.y <= self.p(746))

    def track(self, event):
        if self.drag:
            self.seek(round(self.total*(event.x/self.scale-180)/313))

    def release(self, event):
        self.drag = False

    def stone(self, x, y, r, black):
        self.dot(x+.7, y+1.5, r+.4, "#906a42" if x<630 else "#c4cdc5")
        shades = (["#101415","#1b2021","#252b2b","#303636","#414646","#535858"] if black else
                  ["#b1aa9c","#dbd9d1","#ecebe4","#f6f6f0","#fdfdfa","#ffffff"])
        for i, color in enumerate(shades):
            self.dot(x-r*i*.058, y-r*i*.068, r*(1-i*.146), color)

    def draw_board(self):
        self.rect(28, 87, 588, 588, "#ceb38b", 15)
        self.rect(28, 83, 588, 588, "#e9bd7a", 15)
        for i in range(1, 194):
            x = 30+3*i
            tone = ["#e7ba77","#ebc07e","#ebbf7d","#e8bc79","#e9bd7a"][i*i%7%5]
            self.c.create_line(self.p(x),self.p(96),self.p(x+1),self.p(660), fill=tone)
        for i in range(19):
            x, y = 70+28*i, 125+28*i
            for a,b,c,d in ((x,125,x,629),(70,y,574,y)):
                self.c.create_line(*map(self.p,(a,b,c,d)),fill="#795529" if i not in (0,18) else "#523812")
            for row in (99,655):
                self.text(x,row,COLUMNS[i],12,"#69461f",True,"center","Segoe UI")
            for col in (44,600):
                self.text(col,y,19-i,12,"#69461f",True,"center","Segoe UI")
        for i in (3,9,15):
            for j in (3,9,15):
                self.dot(70+i*28,125+j*28,3.2,"#63451f")
        for idx, stone in enumerate(self.game.boards[self.ply]):
            if stone:
                self.stone(70+(idx%19)*28,125+(idx//19)*28,13,stone==1)
        for turn, ink in ((self.source, "#43d9b0"), (self.ply,"#ff7546")):
            if turn:
                idx = self.game.point(self.game.moves[turn-1][1])
                x, y = 70+(idx%19)*28,125+(idx//19)*28
                self.dot(x,y,8,"","#17372b" if turn==self.source else "#8a361b",4)
                self.dot(x,y,8,"",ink,2)

    def choose(self, condition, tier, ply=None):
        if not self.busy:
            data = next(r for r in self.study if r["condition"]==condition and r["katago_tier"]==tier)
            self.folder = None
            self.load(data, self.ply if ply is None else ply, "Study replays")

    def load(self, data, ply, label):
        board = position(data["moves"])
        if getattr(self, "label", None) == "Study replays":
            self.last_replay = self.record["condition"], self.record["katago_tier"], self.ply
        self.pause()
        self.record, self.game, self.label = data, board, label
        self.ply = min(self.total, max(0, ply))
        self.message = ""
        self.template = experiment.DEFAULT_PROMPT
        self.draw()

    def pause(self):
        if self.timer:
            self.root.after_cancel(self.timer)
            self.timer = None

    def seek(self, ply):
        if not self.busy and ply is not None:
            self.pause()
            self.ply = max(0,min(self.total, ply))
            self.draw()

    def toggle(self):
        if self.busy or not self.total:
            return
        if self.timer:
            self.pause()
            self.draw()
        else:
            if self.ply == self.total:
                self.ply = 0
            self.timer = self.root.after(700//self.speed, self.advance)
            self.draw()

    def advance(self):
        self.timer = None
        self.ply = min(self.total,self.ply+1)
        if self.ply < self.total:
            self.timer = self.root.after(700//self.speed,self.advance)
        self.draw()

    def change_speed(self):
        self.speed = {1:2, 2:4, 4:1}[self.speed]
        self.draw()

    def on_scroll(self, a, b):
        self.scroll.set(a,b)
        if float(a)<=0 and float(b)>=1:
            self.scroll.place_forget()
        else:
            self.scroll.place(x=self.p(995), y=self.p(440), width=self.p(14), height=self.p(204))

    def draw_notes(self, turn, note, source):
        n = self.notes
        n.configure(state="normal",cursor="arrow")
        n.delete("1.0","end")
        if not turn:
            n.insert("end","Press Play or drag the timeline to inspect the board and the notes generated on each Black turn.")
        elif self.record["condition"]=="direct":
            n.insert("end","Direct prompting\n\n","source")
            n.insert("end","The model chooses a move from the board, move history and legal placements. This condition reads and writes no strategic notes.")
        elif not note:
            n.insert("end","No note was saved for this move.")
        else:
            if source:
                n.insert("end",f"Retrieved from move {self.source}  ·  {source['move']}","jump")
                n.insert("end","   ↗\n","source")
                n.insert("end",source["note"]+"\n","body")
                n.insert("end",note.get("retrieval",{}).get("reason","")+"\n","context")
            else:
                n.insert("end","No earlier note was available.\n\n","context")
            n.insert("end",f"Written on move {turn}  ·  {note['move']}\n","current")
            n.insert("end",note["note"])
        n.configure(state="disabled")
        n.place(x=self.p(658),y=self.p(438),width=self.p(334),height=self.p(213))
        n.yview_moveto(0)

    def draw_engine_moves(self):
        """Show recent coordinates and referee readings instead of prompt notes."""
        self.notes.place_forget()
        self.scroll.place_forget()
        self.text(656,415,"Recent moves",15,INK,True)
        self.text(1008,415,"Strong referee",13,JADE,True,"e")
        if not self.ply:
            self.text(656,466,"KataGo plays both colors locally.",15,MUTED)
            self.text(656,492,"The referee estimates the lead after each move.",13,MUTED)
            return
        estimates = {r["ply"]:r for r in self.record["referee_evaluations"]}
        for row, turn in enumerate(range(self.ply,max(0,self.ply-7),-1)):
            y = 452 + row*31
            color, move = self.game.moves[turn-1]
            if not row:
                self.rect(648,y-14,368,29,PALE,7)
            self.text(658,y,f"{turn}",13,MUTED)
            self.dot(709,y,6,INK if color=="B" else "white",MUTED)
            self.text(727,y,"Black" if color=="B" else "White",14,INK)
            self.text(810,y,move,14,INK,True)
            if turn in estimates:
                lead = -estimates[turn]["white_lead"]
                self.text(1007,y,f"{'Black' if lead>=0 else 'White'} +{abs(lead):.1f} pts",
                          13,JADE if not row else MUTED,False,"e")

    def draw(self):
        self.c.delete("all")
        self.actions = []
        r, ply = self.record, self.ply
        tier, mode = r["katago_tier"], r["condition"]
        engines_only = mode == "selfplay"
        limit = r.get("move_limit", self.total)
        by_ply = {n["ply"]: n for n in r["notes"]}
        black_turn = ply if ply%2 else max(0,ply-1)
        note = by_ply.get(black_turn)
        source = by_ply.get((note or {}).get("retrieval",{}).get("source_ply"))
        self.source = source["ply"] if source else None
        self.c.create_image(self.p(48),self.p(41),image=self.icon)
        self.text(79,39,"Go Notes",26,INK,True,family="Segoe UI")
        if self.busy:
            self.text(218, 43, "19 × 19   /   Experiment in progress", 15, MUTED)
        else:
            self.rect(220, 14, 285, 54, "#0a2126", 11)
            self.text(235, 31, "KataGo Elo", 14, "white", True)
            self.text(235, 51, "Select a model  ↗", 12, "#8edbc1")
            points = [(361+18*i, 56-31*engine.RATINGS[k]/14000) for i,k in enumerate(LEVELS)]
            self.c.create_line(*(self.p(v) for pt in points for v in pt), fill="#66edbd", width=2)
            for k, (x,y) in zip(LEVELS, points):
                self.dot(x, y, 4 if k==tier else 3, "white" if k==tier else "#66edbd")
                self.actions.append((x-9,14,x+9,68,lambda key=k:self.setup(key)))
            self.actions.append((220,14,505,68,self.setup))
        self.button(533,23,150,37,"Sources & licenses", self.licenses, "plain",size=13)
        self.button(689,23,74,37,"Run files", self.open_folder, "plain",size=13)
        self.button(774,23,101,37,"Open replay", self.open_record, "", self.busy,13)
        self.button(885,23,143,37,"Stop run" if self.busy else "New experiment",
                    self.cancel if self.busy else self.setup, "warn" if self.busy else "active")
        self.draw_board()
        self.rect(636,83,392,164,"white",15)
        self.text(656,109,self.label,15,INK,True)
        cap = "No limit" if limit is None else ("1 move" if limit==1 else f"{limit} moves")
        self.text(1007,109,f"{cap}   /   7.5 komi",13,MUTED,False,"e")
        if self.label == "Study replays":
            for i,(key,name) in enumerate(MODES.items()):
                self.button(656+119*i,135,113,37,name,lambda k=key:self.choose(k,tier),
                            "active" if key==mode else "paper")
            for i, key in enumerate(STUDY_TIERS):
                x = 656+89*i
                bg, fg = (PALE, JADE) if key==tier else (PAPER, INK)
                self.rect(x, 181, 84, 51, bg, 9)
                self.text(x+42, 196, key, 13, fg, True, "center")
                self.text(x+42, 216, f"{engine.RATINGS[key]:,.1f}", 12, MUTED, False, "center")
                self.actions.append((x,181,x+84,232,lambda t=key:self.choose(mode,t)))
        else:
            black = "KataGo" if engines_only else "DeepSeek"
            setting = f"{engine.RATINGS[r['black_tier']]:,.1f}" if engines_only else MODES[mode]
            for dx,side,name in ((0,"Black",f"{black}  ·  {setting}"),
                                 (182,"White",f"KataGo  ·  {engine.RATINGS[tier]:,.1f}")):
                self.text(656+dx,143,side,13,MUTED)
                self.text(656+dx,165,name,15,INK,True)
            if self.busy:
                self.text(656,209,"16 visits per move   /   Strong referee",13,JADE,True)
            else:
                self.button(656,190,352,36,"Back to study replays",
                            lambda:self.choose(*self.last_replay), "light")
        self.rect(636,261,392,117,INK,15)
        ev = next((v for v in reversed(r["referee_evaluations"]) if v["ply"] == ply),None)
        self.text(656,286,"Black   ·   KataGo" if engines_only else "Black   ·   DeepSeek Flash",14,"#ffffff",True)
        self.text(1008,286,"KataGo   ·   White",14,"#ffffff",True,"e")
        self.rect(656,310,352,7,"#e7ebe5" if ev else "#415955",3)
        if ev:
            self.rect(656,310,max(1,352*ev["black_win"]),7,"#63d6ae",3)
            lead = -ev["white_lead"]
            line = f"Black {ev['black_win']:.1%}    White {ev['white_win']:.1%}"
            self.text(656,345,line,13,"#d7eee6")
            self.text(1008,345,f"{'Black' if lead>=0 else 'White'} +{abs(lead):.1f} pts",13,"#ffffff",True,"e")
        else:
            self.text(656,345,"No referee estimate for this position.",13,"#d7eee6")
        self.rect(636,392,392,282,"white",15)
        if engines_only:
            self.draw_engine_moves()
        else:
            self.text(656,415,"Strategic notes" if ply%2 else "Last Black turn",15,INK,True)
            self.button(898,400,111,29,"View prompt",self.preview,"light",size=13)
            self.draw_notes(black_turn, note, source)
        self.button(28,697,42,42,"‹",lambda:self.seek(ply-1),"",self.busy or not ply,23)
        self.button(77,697,44,42,"Ⅱ" if self.timer else "▶",self.toggle,"active",self.busy or not self.total,15)
        self.button(128,697,42,42,"›",lambda:self.seek(ply+1),"",self.busy or ply==self.total,23)
        self.rect(180,716,313,5,"#d1dcd5",2)
        goal = limit if self.busy else self.total
        pct = ply/max(1,goal or self.total)
        self.rect(180,716,313*pct,5,JADE,2)
        self.dot(180+313*pct,718,6,JADE)
        progress = str(ply) if goal is None else f"{ply} / {goal}"
        self.text(532,718,progress,14 if len(progress)<=7 else 12,INK,True,"center")
        self.button(572,697,44,42,f"{self.speed}×",self.change_speed,"",self.busy,14)
        move = self.game.moves[ply-1] if ply else None
        desc = "Empty board" if not move else f"Move {ply}   ·   {'Black' if move[0]=='B' else 'White'} {move[1]}"
        self.dot(653,707,5,RED)
        self.text(665,707,desc,14,INK,True)
        if self.source:
            self.dot(839,707,5,JADE)
            self.button(851,690,162,34,f"Go to move {self.source}  ↗",lambda:self.seek(self.source),"light",self.busy,13)
        status = self.message or "Strong referee estimate only. No winner is assigned."
        if r.get("result") and ply==self.total:
            status = f"No legal placement left. Final area score: {r['result']}"
        self.text(647,744,status,13,MUTED)

    def open_folder(self):
        try:
            RUNS.mkdir(exist_ok=True, parents=True)
            os.startfile(str(self.folder if self.folder and self.folder.is_dir() else RUNS))
        except OSError:
            messagebox.showerror("Run files", "Could not open the local run folder.")

    def open_record(self):
        self.pause()
        self.draw()
        path = filedialog.askopenfilename(title="Open a 19×19 study record",
                                          filetypes=[("Go Notes", "*.json *.sgf")],
                                          initialdir=str(RUNS) if RUNS.exists() else None)
        if path:
            try:
                data = read_record(path)
                self.load(data, len(data["moves"]), "Local replay")
                self.folder = Path(path).parent
            except (ValueError, OSError):
                messagebox.showerror("Unable to open record", "Choose a 19×19 game.json or game.sgf exported by this study.")

    def dialog(self, title):
        self.pause()
        self.draw()
        w = tk.Toplevel(self.root, bg=PAPER)
        w.title(title)
        w.transient(self.root)
        w.grab_set()
        w.bind("<Escape>", lambda e: w.destroy())
        w.geometry(f"+{self.root.winfo_x()+self.p(165)}+{self.root.winfo_y()+self.p(45)}")
        return w

    def licenses(self):
        w = self.dialog("Sources and licenses")
        sources = BASE/"notices"
        names = ["SOURCES.txt"] + sorted(p.name for p in sources.glob("*.txt") if p.name!="SOURCES.txt")
        selector = ttk.Combobox(w, state="readonly", values=names, font=self.font(14))
        selector.pack(fill="x",padx=18,pady=14)
        selector.current(0)
        body = ScrolledText(w, wrap="word", width=82, height=27, relief="flat", padx=12, pady=12,
                            font=self.font(14, family="Segoe UI"), fg=INK)
        body.pack(expand=True,fill="both", padx=18, pady=(0,18))

        def show(event=None):
            body.configure(state="normal")
            body.delete("1.0","end")
            body.insert("1.0",(sources/selector.get()).read_text(encoding="utf-8-sig"))
            body.configure(state="disabled")
            body.yview_moveto(0)
        selector.bind("<<ComboboxSelected>>", show)
        show()

    def preview(self):
        # Rebuild the first request for Black from the board *before* that move.
        turn = max(1, self.ply if self.ply%2 else self.ply-1)
        before = position(self.game.moves[:turn-1])
        earlier = [n for n in self.record["notes"] if n["ply"] < turn]
        mode = self.record["condition"]
        source = experiment.select_note(before,earlier,mode)[0] if mode!="direct" else None
        text = experiment.render_prompt(before,self.template,before.legal_moves(),mode,source)
        w = self.dialog(f"Move {turn}   ·   {MODES[mode]}   ·   Prompt preview")
        tip = ("Reconstructed from the default template. Retry messages are omitted." if self.label=="Local replay" else
               "First prompt for this Black turn, rebuilt from the prior position and notes.")
        tk.Label(w,text=tip,bg=PAPER,fg=INK,font=self.font(14)).pack(anchor="w",padx=18,pady=12)
        box = ScrolledText(w,width=78,height=29,wrap="word",relief="flat",font=self.font(14,family="Consolas"),
                           padx=10,pady=10,fg=INK)
        box.pack(expand=True,fill="both",padx=18,pady=(0,16))
        box.insert("1.0",text)
        box.configure(state="disabled")

    def setup(self, selected=None):
        if self.busy:
            return
        w = self.dialog("New experiment   ·   19×19")
        w.resizable(False, False)
        p = self.p
        width, height = 1010, 650
        x = self.root.winfo_rootx() + p((WIDTH-width)/2)
        y = self.root.winfo_rooty() + p((HEIGHT-height)/2)
        x = max(0, min(x, w.winfo_screenwidth()-p(width)-16))
        y = max(32, min(y, w.winfo_screenheight()-p(height)-60))
        w.geometry(f"{p(width)}x{p(height)}+{x}+{y}")

        def place(widget, x, y, width, height):
            widget.place(x=p(x), y=p(y), width=p(width), height=p(height))
            return widget

        def label(parent, text, x, y, width=292, height=24, size=14, bold=False, color=INK):
            return place(tk.Label(parent, text=text, anchor="w", justify="left", bd=0, padx=0,
                                  bg=parent["bg"], fg=color, font=self.font(size, bold)),
                         x, y, width, height)

        mode = self.record["condition"]
        match = tk.StringVar(w, "selfplay" if mode=="selfplay" else "model")
        label(w, "New experiment", 22, 12, 270, 44, 25, True)
        label(w, "19 × 19     /     7.5 komi     /     16 visits per KataGo move", 24, 51, 407, 24, 13, False, MUTED)
        choices = []
        for i, (value, title) in enumerate((("model","DeepSeek vs KataGo"), ("selfplay","KataGo vs KataGo"))):
            button = tk.Radiobutton(w, name=value, text=title, variable=match, value=value,
                                    indicatoron=False, selectcolor=JADE, bd=0, highlightthickness=0,
                                    activebackground=PALE, activeforeground=INK, font=self.font(14, True),
                                    relief="flat", overrelief="flat", cursor="hand2")
            choices.append(place(button, 562+i*216, 24, 210, 43))

        form = place(tk.Frame(w, bg="white"), 686, 90, 302, 520)
        previous = self.record.get("move_limit", experiment.DEFAULT_MOVE_LIMIT)
        unlimited = tk.BooleanVar(w, previous is None)
        label(form, "Total moves", 16, 13, 165, 26, 16, True)
        limit = place(ttk.Combobox(form, name="limit", values=(25,50,100,150,200,300),
                                   font=self.font(15)), 16, 46, 133, 32)
        limit.set(str(previous or experiment.DEFAULT_MOVE_LIMIT))
        place(tk.Checkbutton(form, name="unlimited", text="No limit", variable=unlimited, bg="white",
                             activebackground="white", fg=INK, font=self.font(14), highlightthickness=0,
                             cursor="hand2"), 155, 46, 120, 32)
        detail = label(form, "", 16, 82, 275, 25, 13, False, MUTED)
        place(tk.Frame(form, bg=LINE), 16, 116, 270, 1)
        model_fields = tk.Frame(form, bg="white")
        label(model_fields, "Black prompt", 0, 0, 144, 32, 14, True)
        policy = place(ttk.Combobox(model_fields, name="policy", state="readonly",
                                    values=list(MODES.values()), font=self.font(14)), 149, 0, 121, 32)
        policy.set(MODES.get(mode, "RAG"))
        label(model_fields, "DeepSeek API key", 0, 42, bold=True)
        key = place(ttk.Entry(model_fields, name="key", show="●", font=self.font(14)), 0, 70, 270, 31)
        label(model_fields, "Prompt template", 0, 111, bold=True)
        editor = ScrolledText(model_fields, wrap="word", font=self.font(13, family="Consolas"),
                              bd=0, padx=p(8), pady=p(6), fg=INK, bg=PAPER)
        place(editor, 0, 141, 270, 128)
        editor.insert("1.0", experiment.DEFAULT_PROMPT)
        label(model_fields, "High reasoning effort. Up to three paid\nrequests per Black move.",
              0, 277, 270, 45, 13, False, MUTED)

        local_fields = tk.Frame(form, bg="white")
        label(local_fields, "Rating difference", 0, 0, bold=True)
        gap = label(local_fields, "", 0, 25, 268, 44, 28, True, JADE)
        higher = label(local_fields, "", 0, 69, 270, 24, 14, False, MUTED)
        place(tk.Frame(local_fields, bg=LINE), 0, 109, 270, 1)
        label(local_fields, "Choose both networks", 0, 125, bold=True)
        label(local_fields, "Select Black or White above the chart,\nthen click a point. Use the center arrows\nto swap the two networks.",
              0, 153, 271, 66, 13, False, MUTED)
        label(local_fields, "Local comparison", 0, 235, bold=True)
        label(local_fields, "Two independent KataGo engines.\nNo API key or usage fees.",
              0, 261, 270, 50, 13, False, MUTED)
        label(w, "Reference Elo from the kata1 pool. The Strong referee uses 16 visits.",
              24, 612, 420, 29, 13, False, MUTED)
        footer = label(w, "", 459, 612, 530, 29, 13, False, MUTED)

        def update_selection():
            delta = engine.RATINGS[chart.black] - engine.RATINGS[chart.white]
            gap.configure(text=f"{abs(delta):,.1f} Elo")
            higher.configure(text="Same network on both sides" if delta == 0 else
                             f"{'Black' if delta > 0 else 'White'} has the higher rating")
            heavy = any(engine.TARGETS[k] >= 12000 for k in
                        ([chart.black, chart.white] if chart.local else [chart.white]))
            note = ("Large networks can take tens of seconds per move on CPU." if heavy else
                    "Missing engine files and weights download on start.")
            footer.configure(text=note, fg=RED if heavy else MUTED)

        chart = EloChart(w, self.scale, selected or self.record["katago_tier"],
                         self.record.get("black_tier") or "Medium", update_selection)
        place(chart, 22, 90, chart.WIDTH, chart.HEIGHT)

        def start():
            count = None
            if not unlimited.get():
                value = limit.get().strip()
                try:
                    if not value.isascii() or not value.isdecimal() or int(value)<1:
                        raise ValueError
                    count = int(value)
                except ValueError:
                    messagebox.showerror("Invalid move limit","Enter a positive whole number or select No limit.",parent=w)
                    limit.focus_set()
                    return
            if match.get()=="selfplay":
                params = ("selfplay",chart.white,"",None)
                black_tier = chart.black
            else:
                api_key = key.get().strip()
                prompt = editor.get("1.0","end-1c")
                condition = list(MODES)[policy.current()]
                if not api_key or api_key in prompt or not api_key.isascii() or not api_key.isprintable():
                    messagebox.showerror("Cannot start","Enter a valid API key and keep it out of the prompt template.",parent=w)
                    return
                try:
                    initial = Game()
                    experiment.render_prompt(initial,prompt,initial.legal_moves(),condition)
                except (KeyError,ValueError):
                    messagebox.showerror("Invalid template","Check the prompt and its template variables.",parent=w)
                    return
                if count is None and not messagebox.askokcancel("No move limit",
                        "Paid API calls will continue until you stop the run or no legal placement remains. Continue?",
                        parent=w,default="cancel"):
                    return
                params = (condition,chart.white,api_key,prompt)
                black_tier = None
            w.destroy()
            self.start(*params,move_limit=count,black_tier=black_tier)

        go = tk.Button(form, name="start", command=start, fg="white", bg=JADE, activebackground=INK,
                       activeforeground="white", font=self.font(15,True), bd=0, cursor="hand2")
        place(go, 16, 460, 270, 44)

        def show_limit(*_):
            limit.configure(state="disabled" if unlimited.get() else "normal")
            detail.configure(text="Until stopped or no move is legal." if unlimited.get()
                             else "Both sides combined. Type any count.")

        def switch(*_):
            local = match.get()=="selfplay"
            for button in choices:
                button.configure(bg="white", fg="white" if button.cget("value")==match.get() else INK)
            if local:
                model_fields.place_forget()
                place(local_fields, 16, 131, 271, 321)
                go.configure(text="Start KataGo vs KataGo")
            else:
                local_fields.place_forget()
                if not key.get():
                    key.insert(0, os.environ.get("DEEPSEEK_API_KEY", ""))
                place(model_fields, 16, 131, 271, 321)
                go.configure(text="Start run with paid API calls")
            chart.set_mode(local)
            chart.focus_set()

        match.trace_add("write", switch)
        unlimited.trace_add("write", show_limit)
        show_limit()
        switch()
        w.after_idle(chart.focus_set)

    def start(self, mode, tier, key, prompt, *, move_limit=experiment.DEFAULT_MOVE_LIMIT, black_tier=None):
        local = mode == "selfplay"
        self.load(dict(condition=mode, katago_tier=tier, moves=[], notes=[], move_limit=move_limit,
                       black_tier=black_tier, result=None,
                       referee_evaluations=[]),0,"Live experiment")
        self.template = prompt
        self.busy = True
        self.stop = threading.Event()
        events, stop = queue.Queue(), self.stop
        self.folder = folder = RUNS / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        self.message = "Preparing KataGo and verifying selected networks…"
        self.draw()

        def worker():
            try:
                required = (tier, "Strong", black_tier) if local else (tier, "Strong")
                if not engine.installed(required):
                    events.put(("install", None))
                    engine.install(required)
                if stop.is_set():
                    raise InterruptedError
                reason = experiment.play(folder,key,mode,tier,events.put,stop,template=prompt,
                                         move_limit=move_limit,black_tier=black_tier)
                events.put(("complete",reason))
            except InterruptedError:
                events.put(("finished","Run stopped."))
            except Exception as exc:
                text = str(exc).replace(key, "[hidden]") if key else str(exc)
                events.put(("error",text[:300] or "Check the connection, API settings and engine."))

        def poll():
            changed = False
            while not events.empty():
                kind, value = events.get()
                changed = True
                if kind=="move":
                    self.game.play(value[1])
                    self.record["moves"].append(value)
                    self.ply = self.total
                    self.message = ("Waiting for DeepSeek…" if not local and self.ply%2==0
                                    else "KataGo is calculating the next move…")
                elif kind=="referee":
                    self.record["referee_evaluations"].append(value)
                elif kind=="note":
                    self.record["notes"].append(value)
                elif kind=="install":
                    self.message = "Downloading and verifying missing KataGo files…"
                elif kind=="started":
                    self.message = "Loading the selected networks and the referee…"
                elif kind=="ready":
                    self.message = "KataGo is calculating the first move…" if local else "Requesting the first move…"
                elif kind=="retry":
                    self.message = "The response failed validation. Retrying…"
                else:
                    self.busy = False
                    self.label = "Run replay"
                    if kind=="complete":
                        if value=="no_legal_placement":
                            self.record["result"] = result_text(self.game.score())
                        self.message = "Run complete. The record is saved."
                    else:
                        self.message = "Run interrupted. Existing records have been kept." if kind=="error" else value
                    if kind=="error":
                        messagebox.showerror("Run interrupted",value)
                if self.stop.is_set() and self.busy:
                    self.message = "Stopping when the current request finishes."
            if changed:
                self.draw()
            if self.busy:
                self.root.after(80,poll)
        threading.Thread(target=worker,daemon=True).start()
        self.root.after(80,poll)

    def cancel(self):
        self.stop.set()
        self.message = "Stopping when the current request finishes."
        self.draw()

    def close(self):
        if self.busy:
            warning = "Stop the run and exit? Completed moves are saved."
            if self.record["condition"] != "selfplay":
                warning += " Pending API requests may still incur charges."
            if not messagebox.askokcancel("Quit",warning):
                return
            self.stop.set()
            engine.shutdown()
        self.root.destroy()


if __name__ == "__main__":
    window = tk.Tk()
    app = App(window)
    if "--models" in sys.argv:
        window.after(150, app.setup)
    window.mainloop()
