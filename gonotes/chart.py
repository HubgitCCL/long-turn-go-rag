"""KataGo checkpoint picker. Plot positions use the published kata1 ratings."""
import tkinter as tk

from . import engine

DARK, MINT, GOLD = "#0a2126", "#66edbd", "#ffc681"
TEXT, DIM, RULE = "#f3fcf9", "#a1bfbc", "#254349"
LEVELS = tuple(engine.TARGETS)


def closest(tier):
    """Map a replay to the nearest selectable checkpoint without changing the replay."""
    return min(LEVELS, key=lambda k: abs(engine.RATINGS[tier] - engine.RATINGS[k]))


class EloChart(tk.Canvas):
    WIDTH, HEIGHT = 650, 520
    X0, DX, FLOOR = 77, 75, 373

    def __init__(self, parent, scale, white, black, changed, swap, *, referee=None):
        self.scale = scale
        self.p = lambda v: round(v * scale)
        super().__init__(parent, name="chart", width=self.p(self.WIDTH), height=self.p(self.HEIGHT),
                         bg=DARK, highlightthickness=0, bd=0, takefocus=True)
        self.white, self.black = closest(white), closest(black)
        self.enabled, self.side, self.hover = {"white"}, "white", None
        if referee is not None:
            self.referee = closest(referee)
            self.enabled, self.side = {"referee"}, "referee"
        self.pulse = None
        self.changed, self.swap = changed, swap
        self.bind("<Motion>", self.motion)
        self.bind("<Leave>", lambda _: self.preview(None))
        self.bind("<Button-1>", self.pick)
        for key in ("Left", "Right", "Home", "End", "b", "w", "s", "Up", "Down"):
            self.bind(f"<{key}>", self.navigate)
        self.draw()

    def set_sides(self, sides):
        """Only KataGo players receive a reference rating or a chart marker."""
        self.enabled = set(sides)
        self.select(self.side if self.side in self.enabled else next(iter(self.enabled)))

    def destroy(self):
        if self.pulse is not None:
            self.after_cancel(self.pulse)
        super().destroy()

    @property
    def current(self):
        return getattr(self, self.side)

    def select(self, action):
        if action == "swap":
            self.swap()
            self.highlight(0)
            return
        elif action in ("black", "white"):
            if action in self.enabled:
                self.side = action
        else:
            setattr(self, self.side, action)
        self.hover = None
        self.draw()
        self.changed()
        if action in LEVELS:
            self.highlight(0)

    def highlight(self, frame):
        """Briefly expand the selection ring, then leave the static stone visible."""
        self.delete("pulse")
        self.pulse = None
        colors = ("#c8fff0", "#96dcc9", "#6bb4a6", "#57988e", "#35716e", "#255352")
        if frame < len(colors):
            x, y = self.points[self.current]
            r = 15 + frame * 1.4
            self.create_oval(*map(self.p, (x-r,y-r,x+r,y+r)), outline=colors[frame], tags="pulse")
            self.pulse = self.after(35, self.highlight, frame+1)

    def navigate(self, event):
        key = event.keysym
        if key in ("Left", "Right", "Home", "End"):
            i = LEVELS.index(self.current) + (1 if key == "Right" else -1)
            i = {"Home": 0, "End": len(LEVELS)-1}.get(key, i)
            self.select(LEVELS[max(0, min(len(LEVELS)-1, i))])
        elif self.side != "referee":
            self.select("swap" if key == "s" else "black" if key in ("Up", "b") else "white")
        return "break"

    def hit(self, event):
        x, y = event.x / self.scale, event.y / self.scale
        if self.side != "referee" and 64 <= y <= 138:
            if "white" in self.enabled and 352 <= x <= 626:
                return "white"
            if "black" in self.enabled and 24 <= x <= 298:
                return "black"
            if 305 <= x <= 345 and 81 <= y <= 121:
                return "swap"
        i = round((x - self.X0) / self.DX)
        if 158 <= y <= 414 and 0 <= i < len(LEVELS):
            return LEVELS[i]
        return None

    def pick(self, event):
        self.focus_set()
        action = self.hit(event)
        if action:
            self.select(action)

    def motion(self, event):
        action = self.hit(event)
        self.configure(cursor="hand2" if action else "")
        self.preview(action if action in LEVELS else None)

    def preview(self, tier):
        if tier != self.hover:
            self.hover = tier
            self.draw()

    def text(self, x, y, value, size=13, color=TEXT, bold=False, anchor="w", font="Segoe UI"):
        self.create_text(self.p(x), self.p(y), text=value, fill=color, anchor=anchor,
                         font=(font, -max(9, self.p(size)), "bold" if bold else "normal"))

    def line(self, coords, color, width=1, **kw):
        self.create_line(*map(self.p, coords), fill=color, width=max(1, self.p(width)), **kw)

    def dot(self, x, y, r, fill, stroke="", width=1):
        self.create_oval(*map(self.p, (x-r, y-r, x+r, y+r)), fill=fill, outline=stroke,
                         width=max(1, self.p(width)))

    def panel(self, x, y, w, h, color, stroke=""):
        l, t, r, b = x, y, x+w, y+h
        self.create_polygon(*map(self.p, (l+10,t, r-10,t, r,t, r,t+10, r,b-10, r,b,
                                           r-10,b, l+10,b, l,b, l,b-10, l,t+10, l,t)),
                            smooth=True, fill=color, outline=stroke, splinesteps=12)

    def card(self, x, side, tier, accent):
        active = self.side == side
        self.panel(x, 64, 274, 74, "#153c3e" if active else "#112e34", accent if active else RULE)
        black = side == "black"
        self.dot(x+26, 100, 11, "#050e12" if black else "#f1f6f3", "#759593")
        self.dot(x+23, 97, 4, "#354249" if black else "white")
        self.text(x+49, 84, side.upper(), 12, accent if active else DIM, True)
        value = f"{engine.RATINGS[tier]:,.1f} Elo" if tier else "DeepSeek Flash"
        self.text(x+49, 111, value, 20, TEXT, True)
        if active:
            self.text(x+256, 84, "EDITING", 11, accent, True, "e")
        elif tier:
            self.text(x+256, 84, "SELECT", 11, DIM, True, "e")

    def draw(self):
        if self.pulse is not None:
            self.after_cancel(self.pulse)
            self.pulse = None
        self.delete("all")
        judge = self.side == "referee"
        self.text(24, 32, "KataGo referee" if judge else "KataGo network Elo", 22, TEXT, True)
        self.text(625, 32, "Click a point to select the referee" if judge else f"Click a point to set {self.side.title()}", 14,
                  GOLD if self.side == "black" else MINT, True, "e")
        black_tier = self.black if "black" in self.enabled else None
        white_tier = self.white if "white" in self.enabled else None
        if judge:
            white_tier = self.referee
            self.panel(24, 64, 602, 74, "#153c3e", MINT)
            self.text(44, 85, "REFEREE NETWORK", 12, MINT, True)
            self.text(44, 112, f"{engine.RATINGS[self.referee]:,.1f} Elo", 21, TEXT, True)
            self.text(245, 89, "Evaluates each move in a separate process.", 14, TEXT)
            self.text(245, 113, "Neither player sees the estimate.", 14, DIM)
        else:
            self.card(24, "black", black_tier, GOLD)
            self.card(352, "white", white_tier, MINT)
            self.dot(325, 101, 18, "#1d3d43")
            self.text(325, 100, "⇄", 23, TEXT, False, "center", "Segoe UI Symbol")

        def height(elo):
            return self.FLOOR - 179 * elo / 14000

        points = [(self.X0 + self.DX*i, height(engine.RATINGS[k])) for i,k in enumerate(LEVELS)]
        self.points = dict(zip(LEVELS, points))
        # Fade the area under the polyline using a few horizontal bands.
        for j in range(24, 0, -1):
            shade = f"#{10+j//2:02x}{33+j*2:02x}{38+j*2:02x}"
            top = height(14000*j/24)
            edge = [(x, max(y, top)) for x,y in points]
            coords = [points[0][0], self.FLOOR, *(v for pt in edge for v in pt), points[-1][0], self.FLOOR]
            self.create_polygon(*map(self.p, coords), fill=shade)
        if self.hover:
            x, y = self.points[self.hover]
            self.panel(x-34, y-39, 68, 51+self.FLOOR-y, "#1b4143")
        for elo in (0, 4000, 8000, 12000):
            y = height(elo)
            self.text(42, y, f"{elo//1000}k" if elo else "0", 12, DIM, False, "e")
            self.line((54,y,624,y), RULE if elo else "#3a565b")
        for k, (x,y) in zip(LEVELS, points):
            color = MINT if k == white_tier else GOLD if k == black_tier else DIM
            self.line((x,y,x,self.FLOOR), color if k == self.hover or color != DIM else "#31545a",
                      dash=(3, 4))
            target = engine.TARGETS[k]
            self.text(x, 398, f"{target//1000}k" if target else "Base", 13, color, True, "center")
        curve = [v for pt in points for v in pt]
        for width, color in ((10,"#144344"), (6,"#21635b"), (3,MINT)):
            self.line(curve, color, width, joinstyle="round", capstyle="round")
        for k, (x,y) in zip(LEVELS, points):
            white, black = k == white_tier, k == black_tier
            color = MINT if white else GOLD if black else TEXT
            if white or black:
                self.dot(x, y, 14, "#164941" if white else "#53402b", GOLD if black else MINT, 2)
                self.dot(x, y, 8, TEXT if white else "#050e12", MINT if white else GOLD, 2)
            else:
                self.dot(x, y, 6, DARK, MINT, 2)
            if k == self.hover:
                self.dot(x, y, 18 if white or black else 12, "", TEXT)
            self.panel(x-33, y-35, 66, 18, "#1b4143" if k == self.hover else DARK)
            self.text(x, y-26, f"{engine.RATINGS[k]:,.1f}", 13, color, True, "center")

        k = self.hover or self.current
        self.panel(22, 426, 606, 75, "#112e34")
        self.text(38, 449, engine.KATAGO_NETWORKS[k].name[:-7], 15, TEXT, True, font="Consolas")
        self.text(38, 477, f"{engine.RATINGS[k]:,.1f} ± {engine.UNCERTAINTY[k]:.1f} Elo"
                  f"     /     {engine.GAMES[k]:,} rating games", 13, DIM)
        cached = engine.is_cached(k)
        self.text(612, 449, "Cached" if cached else "Download on start", 13,
                  MINT if cached else GOLD, True, "e")
        self.text(612, 477, f"{engine.SIZES[k]/1e6:.1f} MB", 13, DIM, False, "e")
