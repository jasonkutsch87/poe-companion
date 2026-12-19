"""Read a gem's name from a picture of the screen (PoE's gem tooltip, e.g. in the Labyrinth's Divine Font,
where Ctrl+C copies nothing). Local only: tesseract on this PC, no request to GGG.

    find_gem(png, names, cursor=(x, y)) -> {"name", "score", "read"} or None

The gem name in a tooltip is drawn in PoE's gem colour, so those pixels are read first (black on white);
the whole picture in grey is the fallback. Of the lines that match a gem name, the one nearest the mouse wins."""
import difflib, json, os, re, shutil, subprocess, sys, tempfile

GEM = (27, 162, 155)   # #1BA29B, PoE's gem text colour


def available():
    return bool(shutil.which("tesseract"))


def _mask(img, rgb, tol=70):
    from PIL import Image
    r0, g0, b0 = rgb
    px = img.convert("RGB").getdata()
    out = Image.new("L", img.size)
    out.putdata([0 if abs(r - r0) + abs(g - g0) + abs(b - b0) < tol * 2 else 255 for r, g, b in px])
    return out


def _lines(img):
    """[(text, cx, cy)] for each line tesseract finds, centres in the picture's own pixels (before upscaling)."""
    from PIL import Image
    big = img.resize((img.width * 2, img.height * 2), Image.LANCZOS)
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "in.png")
        big.save(p)
        r = subprocess.run(["tesseract", p, "-", "--psm", "11", "tsv"], capture_output=True, text=True, timeout=30)
    rows, out = [l.split("\t") for l in r.stdout.splitlines()[1:]], {}
    for c in rows:
        if len(c) < 12 or not c[11].strip() or float(c[10] or -1) < 0:
            continue
        k = (c[2], c[3], c[4])   # block, paragraph, line
        x, y, w, h = map(int, c[6:10])
        o = out.setdefault(k, {"w": [], "x0": x, "x1": x + w, "y0": y, "y1": y + h})
        o["w"].append(c[11]); o["x0"] = min(o["x0"], x); o["x1"] = max(o["x1"], x + w); o["y0"] = min(o["y0"], y); o["y1"] = max(o["y1"], y + h)
    return [(" ".join(o["w"]), (o["x0"] + o["x1"]) / 4, (o["y0"] + o["y1"]) / 4) for o in out.values()]


def _norm(s):
    return re.sub(r"[^a-z' ]", "", s.lower()).strip()


def _match(text, names):
    t = _norm(text)
    if len(t) < 3:
        return None, 0
    best, score = None, 0
    for n in names:
        s = difflib.SequenceMatcher(None, t, _norm(n)).ratio()
        if s > score:
            best, score = n, s
    return best, score


def _level_quality(lines, x, y):
    """Level and quality from the tooltip lines under the name at (x, y): {"level", "quality"} (None if unread)."""
    out = {"level": None, "quality": 0}
    near = sorted((l for l in lines if y < l[2] < y + 600 and abs(l[1] - x) < 450), key=lambda l: l[2])
    for text, _x, _y in near:
        t = text.replace("O", "0").replace("o", "0") if re.search(r"(?i)level|quality", text) else text
        m = re.search(r"(?i)level\W*(\d{1,2})\b", t)
        if m and out["level"] is None and 1 <= int(m.group(1)) <= 21:
            out["level"] = int(m.group(1))
        m = re.search(r"(?i)quality\W*\+?(\d{1,2})\s*%", t)
        if m and int(m.group(1)) <= 23:
            out["quality"] = int(m.group(1))
    out["corrupted"] = any(re.fullmatch(r"(?i)\W*corrupted\W*", l[0]) for l in near)
    return out


def _pick(line_sets, grey, names, cx, cy):
    names = sorted(set(names))
    for lines in line_sets:
        hits = []
        for text, x, y in lines:
            n, s = _match(text, names)
            if n and s >= 0.82:
                hits.append({"name": n, "score": round(s, 2), "read": text, "x": x, "y": y, "d": ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5})
        if hits:
            # a near-perfect read beats a closer, shakier one
            hits.sort(key=lambda h: (-round(h["score"], 1), h["d"]))
            h = hits[0]
            h.update(_level_quality(grey, h["x"], h["y"]))
            return h
    return None


def find_gem(png, names, cursor=None):
    """{"name", "score", "read", "level", "quality", "corrupted"} or None. level is None if it couldn't be read."""
    if sys.platform == "win32":
        return find_gem_windows(png, names, cursor)
    from PIL import Image, ImageOps
    img = Image.open(png)
    cx, cy = cursor or (img.width / 2, img.height / 2)
    # brightness = the strongest channel, so coloured text (blue quality, red "Corrupted") stays as clear as white
    grey = _lines(ImageOps.invert(ImageOps.autocontrast(img.convert("HSV").getchannel("V"))))
    return _pick([_lines(ImageOps.autocontrast(_mask(img, GEM))), grey], grey, names, cx, cy)


# ---- Windows: the OCR built into Windows 10/11 (Windows.Media.Ocr), through PowerShell, so nothing extra is installed
WIN_OCR = r"""
$ErrorActionPreference = 'Stop'
try {
  Add-Type -AssemblyName System.Runtime.WindowsRuntime
  $null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
  $null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
  $null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
  $null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]
  $asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
  function Await($op, [Type]$t) { $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); $null = $task.Wait(-1); $task.Result }
  $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($env:GEM_OCR_PNG)) ([Windows.Storage.StorageFile])
  $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
  $dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
  # twice the size reads small text better, but the OCR refuses pictures over OcrEngine.MaxImageDimension
  $f = [Math]::Min(2.0, ([Windows.Media.Ocr.OcrEngine]::MaxImageDimension - 10) / [Math]::Max($dec.PixelWidth, $dec.PixelHeight))
  $tf = New-Object Windows.Graphics.Imaging.BitmapTransform
  $tf.ScaledWidth = [uint32]($dec.PixelWidth * $f)
  $tf.ScaledHeight = [uint32]($dec.PixelHeight * $f)
  $tf.InterpolationMode = [Windows.Graphics.Imaging.BitmapInterpolationMode]::Fant
  $bmp = Await ($dec.GetSoftwareBitmapAsync([Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8, [Windows.Graphics.Imaging.BitmapAlphaMode]::Premultiplied, $tf, [Windows.Graphics.Imaging.ExifOrientationMode]::IgnoreExifOrientation, [Windows.Graphics.Imaging.ColorManagementMode]::DoNotColorManage)) ([Windows.Graphics.Imaging.SoftwareBitmap])
  $eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage((New-Object Windows.Globalization.Language 'en-US'))
  if (-not $eng) { $eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }
  if (-not $eng) { throw 'Windows has no OCR language installed' }
  $res = Await ($eng.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
  $stream.Dispose()
  $out = New-Object System.Collections.ArrayList
  foreach ($l in $res.Lines) {
    $x0 = 1e9; $y0 = 1e9; $x1 = 0; $y1 = 0
    foreach ($w in $l.Words) {
      $r = $w.BoundingRect
      $x0 = [Math]::Min($x0, $r.X); $y0 = [Math]::Min($y0, $r.Y)
      $x1 = [Math]::Max($x1, $r.X + $r.Width); $y1 = [Math]::Max($y1, $r.Y + $r.Height)
    }
    $null = $out.Add(@{ t = $l.Text; x = ($x0 + $x1) / 2 / $f; y = ($y0 + $y1) / 2 / $f })
  }
  ConvertTo-Json -Compress -Depth 4 -InputObject @{ lines = @($out) }
} catch {
  $e = $_.Exception
  while ($e.InnerException) { $e = $e.InnerException }   # Wait() wraps the real error in "One or more errors occurred"
  ConvertTo-Json -Compress -InputObject @{ error = ('' + $e.Message + ' (line ' + $_.InvocationInfo.ScriptLineNumber + ')') }
}
"""


def windows_lines(png):
    """[(text, x, y)] from Windows' own OCR. The script runs from a file: through stdin PowerShell mangles multi-line statements."""
    with tempfile.TemporaryDirectory() as d:
        ps1 = os.path.join(d, "gem_ocr.ps1")
        with open(ps1, "w", encoding="utf-8-sig") as fh:
            fh.write(WIN_OCR)
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", ps1],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                           env={**os.environ, "GEM_OCR_PNG": os.path.abspath(png)}, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    out = r.stdout.strip()
    try:
        data = json.loads(out[out.index("{"):]) if "{" in out else {}
    except ValueError:
        data = {}
    if data.get("error") or "lines" not in data:
        why = data.get("error") or (r.stderr.strip() or out or f"PowerShell exit code {r.returncode}, no output")
        raise RuntimeError("Windows OCR: " + " ".join(why.split())[:200])
    lines = data["lines"] or []
    lines = lines if isinstance(lines, list) else [lines]
    return [(l["t"], l["x"], l["y"]) for l in lines]


def find_gem_windows(png, names, cursor=None):
    lines = windows_lines(png)
    cx, cy = cursor or (0, 0)
    return _pick([lines], lines, names, cx, cy)
