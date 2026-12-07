"""Vision connector and comparison-test tests (MADDEN_SPIKE_AGENT_PLAN section 4).

No live model, no network: every call goes through a fake client. Images are synthetic PNGs
written into tmp_path.
"""
import base64
import io
import json
from pathlib import Path

import pytest
import requests
from PIL import Image

from tools.madden_pilot import vision
from tools.madden_pilot import vision_bench


# --------------------------------------------------------------------------- helpers
GOOD = json.dumps({
    "kind": "menu",
    "title": "MAIN MENU",
    "options": ["PLAY", "SETTINGS"],
    "selected": "PLAY",
    "overlays": ["ticker bottom-left"],
    "warning": None,
    "summary": "The main menu with two options.",
})


def png(path, size=(320, 180), colour=(40, 80, 120)):
    Image.new("RGB", size, colour).save(path)
    return path


class FakeOllama:
    """Stands in for the Ollama call: records kwargs and returns a fixed answer."""

    def __init__(self, answer=GOOD, error=None):
        self.answer = answer
        self.error = error
        self.calls = []

    def generate(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.answer


class FakeDeepSeek:
    """Stands in for an OpenAI-compatible client with chat.completions.create."""

    def __init__(self, answer=GOOD, error=None):
        self.answer = answer
        self.error = error
        self.calls = []
        outer = self

        class Completions:
            def create(self, **kwargs):
                outer.calls.append(kwargs)
                if outer.error:
                    raise outer.error
                return {"choices": [{"message": {"content": outer.answer}}]}

        class Chat:
            completions = Completions()

        self.chat = Chat()


class Router(FakeOllama):
    """One test client that serves both backends: generate() for Ollama, chat for DeepSeek."""

    def __init__(self, ollama_error=None, deepseek_answer=GOOD, deepseek_error=None):
        super().__init__(error=ollama_error)
        self.deepseek = FakeDeepSeek(deepseek_answer, deepseek_error)

    @property
    def chat(self):
        return self.deepseek.chat


@pytest.fixture(autouse=True)
def isolated_config(tmp_path, monkeypatch):
    """Point the choice file at tmp and clear ambient vision env vars for every test."""
    choice = tmp_path / "vision_choice.json"
    choice.write_text("{}", encoding="utf-8")
    monkeypatch.setenv(vision.ENV_VISION_CHOICE, str(choice))
    monkeypatch.delenv(vision.ENV_VISION, raising=False)
    monkeypatch.delenv(vision.ENV_VISION_HEAVY, raising=False)
    monkeypatch.setenv(vision.ENV_VISION_FALLBACK, "none")
    return choice


def written_choice(path, payload):
    path.write_text(json.dumps(payload), encoding="utf-8")


# --------------------------------------------------------------------------- describe
def test_describe_reads_good_json(tmp_path):
    frame = png(tmp_path / "frame.png")
    client = FakeOllama(GOOD)
    desc = vision.describe(frame, backend="ollama:test-model", client=client)
    assert desc.kind == "menu"
    assert desc.title == "MAIN MENU"
    assert desc.options == ("PLAY", "SETTINGS")
    assert desc.selected == "PLAY"
    assert desc.overlays == ("ticker bottom-left",)
    assert desc.warning is None
    assert desc.summary.startswith("The main menu")
    assert desc.model == "ollama:test-model"
    assert desc.seconds >= 0.0
    assert client.calls[0]["model"] == "test-model"
    assert client.calls[0]["images"]


def test_describe_tolerates_code_fences_and_prose(tmp_path):
    frame = png(tmp_path / "frame.png")
    answer = "Here you go:\n```json\n" + GOOD + "\n```\nDone."
    desc = vision.describe(frame, backend="ollama:test", client=FakeOllama(answer))
    assert desc.kind == "menu"
    assert desc.options == ("PLAY", "SETTINGS")


def test_describe_malformed_json_goes_to_other(tmp_path):
    frame = png(tmp_path / "frame.png")
    desc = vision.describe(frame, backend="ollama:test",
                           client=FakeOllama("I cannot read this screenshot."))
    assert desc.kind == "other"
    assert "I cannot read this screenshot." in desc.summary
    assert desc.options == ()


def test_describe_unknown_kind_is_coerced(tmp_path):
    frame = png(tmp_path / "frame.png")
    answer = json.dumps({"kind": "scoreboard", "summary": "A scoreboard."})
    desc = vision.describe(frame, backend="ollama:test", client=FakeOllama(answer))
    assert desc.kind == "other"
    assert desc.summary == "A scoreboard."


def test_describe_unreachable_raises(tmp_path):
    frame = png(tmp_path / "frame.png")
    client = FakeOllama(error=requests.ConnectionError("connection refused"))
    with pytest.raises(vision.VisionUnavailable):
        vision.describe(frame, backend="ollama:test", client=client)


def test_describe_missing_frame_raises_unavailable(tmp_path):
    with pytest.raises(vision.VisionUnavailable):
        vision.describe(tmp_path / "nope.png", backend="ollama:test",
                        client=FakeOllama(GOOD))


# --------------------------------------------------------------------------- fallback chain
def test_primary_down_deepseek_answers(tmp_path, isolated_config, monkeypatch):
    written_choice(isolated_config, {"deepseek_images": True})
    monkeypatch.delenv(vision.ENV_VISION_FALLBACK, raising=False)
    frame = png(tmp_path / "frame.png")
    client = Router(ollama_error=requests.ConnectionError("down"))
    desc = vision.describe(frame, backend="ollama:qwen3.5:4b", client=client)
    assert desc.model == "deepseek:deepseek-flash"
    assert desc.kind == "menu"
    assert client.deepseek.calls, "the fallback must make the DeepSeek call"


def test_fallback_none_raises(tmp_path, isolated_config, monkeypatch):
    written_choice(isolated_config, {"deepseek_images": False})
    monkeypatch.delenv(vision.ENV_VISION_FALLBACK, raising=False)
    frame = png(tmp_path / "frame.png")
    client = Router(ollama_error=requests.ConnectionError("down"))
    with pytest.raises(vision.VisionUnavailable):
        vision.describe(frame, backend="ollama:qwen3.5:4b", client=client)
    assert client.deepseek.calls == []


def test_primary_answering_does_not_call_deepseek(tmp_path, isolated_config, monkeypatch):
    written_choice(isolated_config, {"deepseek_images": True})
    monkeypatch.delenv(vision.ENV_VISION_FALLBACK, raising=False)
    frame = png(tmp_path / "frame.png")
    client = Router()
    desc = vision.describe(frame, backend="ollama:qwen3.5:4b", client=client)
    assert desc.model == "ollama:qwen3.5:4b"
    assert client.deepseek.calls == []


# --------------------------------------------------------------------------- DeepSeek request
def test_deepseek_request_carries_downscaled_image_data_uri(tmp_path):
    frame = png(tmp_path / "wide.png", size=(2000, 1000))
    client = FakeDeepSeek(GOOD)
    desc = vision.describe(frame, backend="deepseek:deepseek-flash", client=client)
    assert desc.model == "deepseek:deepseek-flash"
    request = client.calls[0]
    assert request["model"] == "deepseek-flash"
    content = request["messages"][0]["content"]
    text_parts = [part for part in content if part.get("type") == "text"]
    image_parts = [part for part in content if part.get("type") == "image_url"]
    assert text_parts and "Madden" in text_parts[0]["text"]
    assert len(image_parts) == 1
    uri = image_parts[0]["image_url"]["url"]
    assert uri.startswith("data:image/png;base64,")
    with Image.open(io.BytesIO(base64.b64decode(uri.split(",", 1)[1]))) as sent:
        assert sent.width == vision.MAX_WIDTH == 1280
        assert sent.height == 640


def test_ollama_tag_keeps_its_own_colon(tmp_path):
    frame = png(tmp_path / "frame.png")
    client = FakeOllama(GOOD)
    vision.describe(frame, backend="ollama:qwen3.5:4b", client=client)
    assert client.calls[0]["model"] == "qwen3.5:4b"


# --------------------------------------------------------------------------- configuration
def test_backend_parsing():
    assert vision.parse_backend("ollama:qwen3.5:4b") == ("ollama", "qwen3.5:4b")
    assert vision.parse_backend("deepseek:deepseek-flash") == ("deepseek", "deepseek-flash")
    with pytest.raises(ValueError):
        vision.parse_backend("ollama")
    with pytest.raises(ValueError):
        vision.parse_backend("gemini:flash")


def test_env_backend_wins(tmp_path, monkeypatch):
    monkeypatch.setenv(vision.ENV_VISION, "ollama:from-env")
    assert vision.resolve_backend() == "ollama:from-env"
    assert vision.resolve_backend("ollama:base", model="override") == "ollama:override"


def test_choice_file_backend_and_heavy(tmp_path, isolated_config):
    written_choice(isolated_config, {"live": "ollama:live-pick", "heavy": "ollama:heavy-pick"})
    assert vision.default_backend() == "ollama:live-pick"
    assert vision.heavy_backend() == "ollama:heavy-pick"


def test_missing_choice_file_falls_back_gracefully(tmp_path, monkeypatch):
    monkeypatch.setenv(vision.ENV_VISION_CHOICE, str(tmp_path / "missing.json"))
    monkeypatch.delenv(vision.ENV_VISION, raising=False)
    assert vision.read_vision_choice() == {}
    assert vision.default_backend() == vision.DEFAULT_LIVE


# --------------------------------------------------------------------------- vision_bench
def _desc(kind, options=(), selected=None, seconds=1.0):
    return vision.ScreenDescription(kind=kind, title=None, options=tuple(options),
                                    selected=selected, overlays=(), warning=None,
                                    summary="", model="fake", seconds=seconds)


def _five_labels():
    return [
        {"png": "f0", "kind": "menu", "options": ["A", "B"], "selected": "A", "layout": None},
        {"png": "f1", "kind": "hub", "options": [], "selected": None, "layout": None},
        {"png": "f2", "kind": "gameplay", "options": [], "selected": None, "layout": "sn"},
        {"png": "f3", "kind": "dialog", "options": ["YES"], "selected": "NO", "layout": None},
        {"png": "f4", "kind": "loading", "options": [], "selected": None, "layout": None},
    ]


def test_vision_bench_scores_three_models_and_picks_within_budget(tmp_path, monkeypatch):
    labels = _five_labels()
    answers = {
        "ollama:small": [_desc("menu", ["A"], "A", 1.0), _desc("hub", (), None, 1.0),
                         _desc("dialog", (), None, 1.0), _desc("dialog", [], None, 1.0),
                         _desc("menu", (), None, 1.0)],
        "ollama:mid": [_desc("menu", ["A", "B"], "A", 2.0), _desc("hub", (), None, 2.0),
                       _desc("gameplay", (), None, 2.0), _desc("dialog", ["YES"], "NO", 2.0),
                       _desc("menu", (), None, 2.0)],
        "ollama:big": [_desc("menu", ["A", "B"], "A", 4.0), _desc("hub", (), None, 4.0),
                       _desc("gameplay", (), None, 4.0), _desc("dialog", ["YES"], "NO", 4.0),
                       _desc("loading", (), None, 4.0)],
    }
    layouts = {"ollama:small": "standard", "ollama:mid": "sn", "ollama:big": "sn"}
    vram = {"ollama:small": 3.0, "ollama:mid": 4.5, "ollama:big": 7.0}
    calls = {}

    def describe_fn(png, *, backend, timeout=30.0):
        calls.setdefault(backend, []).append(png)
        return answers[backend][int(png[1:])]

    def layout_fn(png, *, backend, timeout=30.0):
        return layouts[backend]

    result = vision_bench.bench(["ollama:small", "ollama:mid", "ollama:big"], labels,
                                describe_fn=describe_fn, layout_fn=layout_fn,
                                vram_fn=vram.__getitem__, budget_gb=5.0)

    scores = result["models"]
    assert scores["ollama:small"]["kind_acc"] == pytest.approx(0.6)
    assert scores["ollama:mid"]["kind_acc"] == pytest.approx(0.8)
    assert scores["ollama:big"]["kind_acc"] == pytest.approx(1.0)
    assert scores["ollama:mid"]["selected_acc"] == pytest.approx(1.0)
    assert scores["ollama:mid"]["layout_acc"] == pytest.approx(1.0)
    assert scores["ollama:small"]["layout_acc"] == pytest.approx(0.0)
    assert scores["ollama:mid"]["median_s"] == pytest.approx(2.0)
    assert scores["ollama:mid"]["p95_s"] == pytest.approx(2.0)
    assert result["live"] == "ollama:mid"          # 4.5 GB fits the 5 GB budget
    assert result["heavy"] == "ollama:big"         # best score overall, over budget
    assert result["labels"] == 5
    assert calls["ollama:mid"] == ["f0", "f1", "f2", "f3", "f4"]

    markdown, choice = vision_bench.write_outputs(result, tmp_path / "bench")
    assert markdown.exists() and choice.exists()
    document = json.loads(choice.read_text())
    assert document["live"] == "ollama:mid"
    assert document["heavy"] == "ollama:big"
    assert "| ollama:mid |" in markdown.read_text()


def test_vision_bench_marks_a_refusing_model_no_vision(tmp_path):
    labels = _five_labels()
    good = _desc("menu")
    blind = "ollama:blind"

    def describe_fn(png, *, backend, timeout=30.0):
        if backend == blind:
            raise vision.VisionUnavailable("no image support")
        return good

    result = vision_bench.bench(["ollama:ok", blind], labels,
                                describe_fn=describe_fn, layout_fn=lambda *a, **k: None,
                                vram_fn=lambda model: 2.0)
    assert result["models"][blind]["status"] == "no vision"
    assert result["models"][blind]["frames"] == 0
    assert result["live"] == "ollama:ok"


def test_bench_parser_help_exits_zero():
    with pytest.raises(SystemExit) as excinfo:
        vision_bench.build_parser().parse_args(["--help"])
    assert excinfo.value.code == 0


def test_parse_layout():
    assert vision_bench.parse_layout("SN") == "sn"
    assert vision_bench.parse_layout("Sunday Night Football") == "sn"
    assert vision_bench.parse_layout("standard") == "standard"
    assert vision_bench.parse_layout("none") is None


# --------------------------------------------------------------------------- labels
def test_build_labels_maps_catalog_screens_and_presentation(tmp_path):
    """A catalog screen's own `selected` row is read from the frame and labelled.

    The frame is synthetic, so it has to draw a selection the reader accepts: `border_highlight`
    needs **both** border runs of an outline to span the label (one run on one side only is a
    neighbour's rule and reads nothing — audit-h4's containment rule), so the drawn outline is one
    white line above the label and one below it, both spanning it, as Madden draws a row."""
    from PIL import ImageDraw

    steps = tmp_path / "runs" / "2026-11-11_1200_test" / "steps"
    steps.mkdir(parents=True)
    frame = steps / "0007_HUB_GAMEDAY.png"
    image = Image.new("RGB", (200, 120), (20, 20, 30))
    draw = ImageDraw.Draw(image)
    draw.rectangle([20, 60, 180, 62], fill=(255, 255, 255))      # the outline's top run
    draw.rectangle([20, 80, 180, 82], fill=(255, 255, 255))      # ... and its bottom run
    image.save(frame)
    frame.with_suffix(".json").write_text(json.dumps({"words": [
        {"text": "ADVANCE WEEK", "box": [20, 63, 160, 15], "line": 0},
        {"text": "MANAGE ROSTER", "box": [20, 10, 160, 15], "line": 1},
    ]}))

    presentation = tmp_path / "presentation.json"
    presentation.write_text(json.dumps([
        {"frame": str(tmp_path / "snap.png"), "kind": "gameplay", "layout": "sn"},
    ]))
    labels = vision_bench.build_labels(pilot_root=tmp_path / "runs",
                                       presentation_path=presentation)
    assert [label["source"] for label in labels] == ["catalog", "presentation"]
    catalog = labels[0]
    assert catalog["screen"] == "HUB_GAMEDAY"
    assert catalog["kind"] == "hub"
    assert catalog["options"] == ["WEEKLY RECAP", "ADVANCE WEEK", "PLAY SEASON GAME"]
    assert catalog["selected"] == "ADVANCE WEEK"
    assert labels[1]["kind"] == "gameplay"
    assert labels[1]["layout"] == "sn"

    # A missing presentation file is skipped quietly.
    assert len(vision_bench.build_labels(pilot_root=tmp_path / "runs",
                                         presentation_path=tmp_path / "absent.json")) == 1


def test_quit_confirm_dialog_button_highlight_without_option_ocr(tmp_path):
    """M-3760: QUIT_CONFIRM with neither YES nor NO in OCR reads the single bright button by geometry."""
    from PIL import ImageDraw
    from tools.madden_pilot import navigate, screens

    cat = screens.load_catalog()
    spec = cat["screens"]["QUIT_CONFIRM"]
    dlg = spec["dialog_buttons"]
    words = [
        {"text": "WARNING", "box": [874, 700, 163, 43], "line": 0},
        {"text": "Are", "box": [795, 768, 38, 18], "line": 1},
        {"text": "you", "box": [839, 773, 37, 17], "line": 1},
        {"text": "sure", "box": [883, 774, 45, 14], "line": 1},
        {"text": "you", "box": [935, 775, 37, 17], "line": 1},
        {"text": "want", "box": [979, 773, 50, 17], "line": 1},
        {"text": "to", "box": [1036, 773, 20, 17], "line": 1},
        {"text": "quit?", "box": [1064, 774, 51, 21], "line": 1},
    ]
    lines = ["WARNING", "Are you sure you want to quit?"]

    # NO selected (matches PSHD/stop_01-7/steps/0050_QUIT_CONFIRM.png: band at y=896..951)
    no_png = tmp_path / "quit_no.png"
    im = Image.new("RGB", (1920, 1080), (15, 18, 25))
    ImageDraw.Draw(im).rectangle([660, 896, 1260, 951], fill=(245, 245, 245))
    im.save(no_png)
    fr_no = screens.Frame(str(no_png), words, lines)
    assert screens.border_highlight(fr_no, spec["options"]) is None
    assert screens.dialog_button_highlight(fr_no, dlg) == "NO"

    # YES selected (band at y=840..895)
    yes_png = tmp_path / "quit_yes.png"
    im2 = Image.new("RGB", (1920, 1080), (15, 18, 25))
    ImageDraw.Draw(im2).rectangle([660, 840, 1260, 895], fill=(245, 245, 245))
    im2.save(yes_png)
    fr_yes = screens.Frame(str(yes_png), words, lines)
    assert screens.dialog_button_highlight(fr_yes, dlg) == "YES"

    # Single-candidate guard: two separated bright bands (both button height, >4px gap) -> None (never guesses)
    both_png = tmp_path / "quit_both.png"
    im3 = Image.new("RGB", (1920, 1080), (15, 18, 25))
    d3 = ImageDraw.Draw(im3)
    d3.rectangle([660, 840, 1260, 888], fill=(245, 245, 245))
    d3.rectangle([660, 898, 1260, 946], fill=(245, 245, 245))
    im3.save(both_png)
    assert screens.dialog_button_highlight(screens.Frame(str(both_png), words, lines), dlg) is None

    # Pilot.highlight("YES") on NO frame presses up onto YES instead of stopping Stuck
    class _FakeDriver:
        def __init__(self, frames):
            self.frames = list(frames)
            self.keys = []

        def call(self, cmd):
            if cmd[0] == "key":
                self.keys.append(cmd[cmd.index("--name") + 1])
                return {"ok": True}
            if cmd[0] == "look":
                fr = self.frames.pop(0)
                out = cmd[cmd.index("--out") + 1]
                Image.open(fr.png).save(out)
                return {"ok": True, "words": fr.words, "lines": fr.lines, "png": out}
            return {"ok": True}

    driver = _FakeDriver([fr_no, fr_yes])
    p = navigate.Pilot(cat, tmp_path, driver=driver, sleep=lambda s: None, clock=lambda: 0.0)
    p.look()
    p.highlight("YES")
    assert driver.keys == ["up"]


def test_real_pshd_quit_confirm_fixture_reads_no_and_presses_up(tmp_path):
    """M-3777 F5: real PSHD stop_01-7 0050_QUIT_CONFIRM frame drops YES/NO from OCR; border_highlight is
    None, dialog_button_highlight reads NO, and Pilot.highlight('YES') presses up once."""
    from pathlib import Path
    from PIL import ImageDraw
    from tools.madden_pilot import navigate, screens

    cat = screens.load_catalog()
    spec = cat["screens"]["QUIT_CONFIRM"]
    fix_dir = Path(__file__).resolve().parent / "fixtures" / "quit_confirm"
    doc = json.loads((fix_dir / "pshd_0050_QUIT_CONFIRM.json").read_text())
    png = str(fix_dir / "pshd_0050_QUIT_CONFIRM.png")
    fr = screens.Frame(png, doc["words"], doc["lines"])
    assert fr.find("YES") is None and fr.find("NO") is None
    assert screens.border_highlight(fr, spec["options"]) is None
    assert screens.dialog_button_highlight(fr, spec["dialog_buttons"]) == "NO"

    # Second frame simulates YES highlighted after pressing up
    yes_png = tmp_path / "yes.png"
    im = Image.new("RGB", (1920, 1080), (15, 18, 25))
    ImageDraw.Draw(im).rectangle([660, 840, 1260, 895], fill=(245, 245, 245))
    im.save(yes_png)
    fr_yes = screens.Frame(str(yes_png), doc["words"], doc["lines"])

    class _Driver:
        def __init__(self):
            self.frames = [fr, fr_yes]
            self.keys = []

        def call(self, cmd):
            if cmd[0] == "key":
                self.keys.append(cmd[cmd.index("--name") + 1])
                return {"ok": True}
            if cmd[0] == "look":
                cur = self.frames.pop(0)
                out = cmd[cmd.index("--out") + 1]
                Image.open(cur.png).save(out)
                return {"ok": True, "words": cur.words, "lines": cur.lines, "png": out}
            return {"ok": True}

    d = _Driver()
    p = navigate.Pilot(cat, tmp_path, driver=d, sleep=lambda s: None, clock=lambda: 0.0)
    p.look()
    p.highlight("YES")
    assert d.keys == ["up"]


def _draw_landing_card_png(path, words, card_index):
    """Draw a synthetic 1922x997 image matching `FRANCHISE` box with one card bottom bar lit."""
    from PIL import ImageDraw

    im = Image.new("RGB", (1922, 997), (15, 25, 50))
    fbox = next(w["box"] for w in words if w["text"].upper() == "FRANCHISE")
    fx, fy, fw, fh = fbox
    if card_index is not None:
        m0, m1 = ((0.05, 0.58), (0.76, 1.29), (1.47, 1.98))[card_index]
        y0 = int(fy + fh + 0.48 * fw)
        y1 = int(fy + fh + 0.58 * fw)
        ImageDraw.Draw(im).rectangle([int(fx + m0 * fw), y0, int(fx + m1 * fw), y1],
                                     fill=(245, 245, 245))
    im.save(path)


def test_protorunc_main_menu_reads_continue_card_and_navigates_to_create_load(tmp_path):
    """M-3940: PROTORUNC 0106_MAIN_MENU drops CONTINUE/CREATE/SEARCH from OCR so classify returns
    MAIN_MENU; landing_card_highlight reads CONTINUE, confirm_on refuses Space on CONTINUE, and
    goto('FRANCHISE_LIST') steps right onto CREATE / LOAD before confirming."""
    from tools.madden_pilot import navigate, screens

    cat = screens.load_catalog()
    fix_dir = Path(__file__).resolve().parent / "fixtures" / "main_menu_cards"
    doc = json.loads((fix_dir / "protorunc_0106_MAIN_MENU.json").read_text())
    png = str(fix_dir / "protorunc_0106_MAIN_MENU.png")
    fr_continue = screens.Frame(png, doc["words"], doc["lines"])
    assert screens.classify(fr_continue, cat) == "MAIN_MENU"
    assert screens.landing_card_highlight(fr_continue) == "CONTINUE"

    # Synthetic CREATE / LOAD, SEARCH, and ambiguous dual-bar frames sharing the same OCR
    c2_png = tmp_path / "c2.png"
    _draw_landing_card_png(c2_png, doc["words"], 1)
    fr_create = screens.Frame(str(c2_png), doc["words"], doc["lines"])
    assert screens.landing_card_highlight(fr_create) == "CREATE / LOAD"

    c3_png = tmp_path / "c3.png"
    _draw_landing_card_png(c3_png, doc["words"], 2)
    fr_search = screens.Frame(str(c3_png), doc["words"], doc["lines"])
    assert screens.landing_card_highlight(fr_search) == "SEARCH"

    both_png = tmp_path / "both.png"
    from PIL import ImageDraw
    im_both = Image.open(png).convert("RGB")
    fbox = next(w["box"] for w in doc["words"] if w["text"].upper() == "FRANCHISE")
    fx, fy, fw, fh = fbox
    ImageDraw.Draw(im_both).rectangle(
        [int(fx + 0.76 * fw), int(fy + fh + 0.48 * fw),
         int(fx + 1.29 * fw), int(fy + fh + 0.58 * fw)],
        fill=(245, 245, 245),
    )
    im_both.save(both_png)
    assert screens.landing_card_highlight(screens.Frame(str(both_png), doc["words"], doc["lines"])) is None

    # confirm_on("MAIN_MENU", "FRANCHISE") refuses to press Space when CONTINUE is highlighted
    class _StaticDriver:
        def __init__(self, fr):
            self.fr = fr
            self.keys = []

        def call(self, cmd):
            if cmd[0] == "look":
                out = cmd[cmd.index("--out") + 1]
                Image.open(self.fr.png).save(out)
                return {"ok": True, "words": self.fr.words, "lines": self.fr.lines, "png": out}
            if cmd[0] == "key":
                self.keys.append(cmd[cmd.index("--name") + 1])
                return {"ok": True}
            return {"ok": True}

    p_refuse = navigate.Pilot(cat, tmp_path / "refuse", driver=_StaticDriver(fr_continue),
                              sleep=lambda s: None, clock=lambda: 0.0)
    p_refuse.look()
    with pytest.raises(navigate.Stuck) as exc:
        p_refuse.confirm_on("MAIN_MENU", "FRANCHISE")
    assert "CONTINUE" in str(exc.value)
    assert p_refuse.driver.keys == []

    # goto("FRANCHISE_LIST") from PROTORUNC 0106_MAIN_MENU presses right -> CREATE / LOAD -> space
    class _NavDriver:
        def __init__(self, start_frames):
            self.frames = list(start_frames)
            self.idx = 0
            self.keys = []

        def call(self, cmd):
            if cmd[0] == "key":
                key = cmd[cmd.index("--name") + 1]
                self.keys.append(key)
                if key == "right":
                    self.idx = min(len(self.frames) - 1, self.idx + 1)
                elif key == "left":
                    self.idx = max(0, self.idx - 1)
                elif key == "space":
                    self.idx = len(self.frames) - 1
                return {"ok": True}
            if cmd[0] == "look":
                cur = self.frames[self.idx]
                out = cmd[cmd.index("--out") + 1]
                if cur.png:
                    Image.open(cur.png).save(out)
                return {"ok": True, "words": cur.words, "lines": cur.lines,
                        "png": out if cur.png else None}
            return {"ok": True}

    list_words = [{"text": "CURRENT", "box": [100, 50, 120, 30], "line": 0},
                  {"text": "FRANCHISES", "box": [230, 50, 160, 30], "line": 0}]
    fr_list = screens.Frame(None, list_words, ["CURRENT FRANCHISES"])
    nav = _NavDriver([fr_continue, fr_create, fr_list])
    p_go = navigate.Pilot(cat, tmp_path / "go", driver=nav, sleep=lambda s: None, clock=lambda: 0.0)
    p_go.goto("FRANCHISE_LIST")
    assert nav.keys == ["right", "space"]
    assert p_go.screen == "FRANCHISE_LIST"

    # Starting on SEARCH presses left -> CREATE / LOAD -> space
    nav_s = _NavDriver([fr_create, fr_search, fr_list])
    nav_s.idx = 1
    p_s = navigate.Pilot(cat, tmp_path / "go_search", driver=nav_s,
                         sleep=lambda s: None, clock=lambda: 0.0)
    p_s.goto("FRANCHISE_LIST")
    assert nav_s.keys == ["left", "space"]
    assert p_s.screen == "FRANCHISE_LIST"


def test_franchise_landing_card_fallback_highlights_create_load_without_ocr(tmp_path):
    """When FRANCHISE_LANDING drops CREATE / LOAD from OCR, landing_card_highlight still reads
    CONTINUE and Pilot.highlight('CREATE / LOAD') moves right onto Card 2."""
    from tools.madden_pilot import navigate, screens

    cat = screens.load_catalog()
    words = [
        {"text": "FRANCHISE", "box": [209, 456, 569, 54], "line": 0},
        {"text": "CONTINUE", "box": [230, 800, 120, 24], "line": 1},
        {"text": "SEARCH", "box": [1050, 800, 90, 24], "line": 2},
    ]
    lines = ["FRANCHISE", "CONTINUE", "SEARCH"]
    p1 = tmp_path / "c1.png"
    p2 = tmp_path / "c2.png"
    _draw_landing_card_png(p1, words, 0)
    _draw_landing_card_png(p2, words, 1)

    class _Driver:
        def __init__(self):
            self.idx = 0
            self.pngs = [p1, p2]
            self.keys = []

        def call(self, cmd):
            if cmd[0] == "key":
                self.keys.append(cmd[cmd.index("--name") + 1])
                self.idx = 1
                return {"ok": True}
            if cmd[0] == "look":
                out = cmd[cmd.index("--out") + 1]
                Image.open(self.pngs[self.idx]).save(out)
                return {"ok": True, "words": words, "lines": lines, "png": out}
            return {"ok": True}

    d = _Driver()
    p = navigate.Pilot(cat, tmp_path / "fl", driver=d, sleep=lambda s: None, clock=lambda: 0.0)
    assert p.look()[1] == "FRANCHISE_LANDING"
    assert p.highlighted() == "CONTINUE"
    p.highlight("CREATE / LOAD")
    assert d.keys == ["right"]
    assert p.highlighted() == "CREATE / LOAD"


def test_main_menu_confirm_refuses_unreadable_real_png_without_card_bar(tmp_path):
    """A real MAIN_MENU screenshot with neither a card bar nor a FRANCHISE border stops Stuck."""
    from tools.madden_pilot import navigate, screens

    cat = screens.load_catalog()
    fix_dir = Path(__file__).resolve().parent / "fixtures" / "main_menu_cards"
    doc = json.loads((fix_dir / "protorunc_0106_MAIN_MENU.json").read_text())
    blank_cards = tmp_path / "no_cards.png"
    _draw_landing_card_png(blank_cards, doc["words"], None)

    class _Driver:
        def __init__(self):
            self.keys = []

        def call(self, cmd):
            if cmd[0] == "look":
                out = cmd[cmd.index("--out") + 1]
                Image.open(blank_cards).save(out)
                return {"ok": True, "words": doc["words"], "lines": doc["lines"], "png": out}
            if cmd[0] == "key":
                self.keys.append(cmd[cmd.index("--name") + 1])
                return {"ok": True}
            return {"ok": True}

    d = _Driver()
    p = navigate.Pilot(cat, tmp_path / "nocard", driver=d, sleep=lambda s: None, clock=lambda: 0.0)
    assert p.look()[1] == "MAIN_MENU"
    with pytest.raises(navigate.Stuck):
        p.confirm_on("MAIN_MENU", "FRANCHISE")
    assert d.keys == []
