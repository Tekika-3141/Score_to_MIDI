from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import threading
import tempfile
from pathlib import Path
from tkinter import BOTH, END, LEFT, RIGHT, filedialog, messagebox, ttk
import tkinter as tk
import xml.etree.ElementTree as ET
from music_engine import convert_musicxml_to_midi, write_report
from image_processing import detect_tempo_hint, preprocess_image

APP_DIR = Path(__file__).resolve().parent
OUT_DIR = APP_DIR / "output"
SUPPORTED = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".omr", ".mxl", ".musicxml", ".xml", ".mscz", ".mscx", ".mid", ".midi"}


def find_program(names: list[str]) -> str | None:
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "MuseScore 4" / "bin" / "MuseScore4.exe",
        Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "MuseScore 4" / "bin" / "MuseScore4.exe",
        Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Audiveris" / "Audiveris.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Audiveris" / "Audiveris.exe",
        Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Tesseract-OCR" / "tesseract.exe",
    ]
    for p in candidates:
        if p.is_file() and p.name.lower().startswith(tuple(n.lower().removesuffix(".exe") for n in names)):
            return str(p)
    return None


def run_process(command: list[str], log, timeout: int = 300) -> None:
    log("実行: " + subprocess.list2cmdline(command))
    env = os.environ.copy()
    local_tessdata = APP_DIR / "tessdata"
    installed_tessdata = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Tesseract-OCR" / "tessdata"
    tessdata = local_tessdata if (local_tessdata / "eng.traineddata").is_file() else installed_tessdata
    if tessdata.is_dir():
        env["TESSDATA_PREFIX"] = str(tessdata)
        tesseract_bin = tessdata.parent
        env["PATH"] = str(tesseract_bin) + os.pathsep + env.get("PATH", "")
    proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace", env=env)
    def pump():
        if proc.stdout:
            for line in proc.stdout:
                if line.strip():
                    log(line.rstrip())
    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    try:
        code = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        reader.join(timeout=3)
        raise RuntimeError(f"処理が{timeout}秒で完了しなかったため停止しました。")
    reader.join(timeout=3)
    if code:
        raise RuntimeError(f"変換プログラムが終了コード {code} を返しました。ログを確認してください。")


def convert(source: Path, outdir: Path, audiveris: str | None, musescore: str | None, make_project: bool, log) -> list[Path]:
    source = source.resolve()
    if not source.is_file() or source.suffix.lower() not in SUPPORTED:
        raise ValueError("対応形式のファイルを選んでください。")
    outdir.mkdir(parents=True, exist_ok=True)
    stem = source.stem
    created: list[Path] = []
    musicxml: Path | None = None
    midi: Path | None = None
    image_tempo: tuple[float, str] | None = None

    if source.suffix.lower() in {".mid", ".midi"}:
        midi = outdir / f"{stem}.mid"
        if source != midi.resolve():
            shutil.copy2(source, midi)
        created.append(midi)
    elif source.suffix.lower() in {".mscz", ".mscx"}:
        if not musescore:
            raise RuntimeError("MuseScore 4 が見つかりません。.mscz/.mscx の変換には MuseScore 4 が必要です。")
        midi = outdir / f"{stem}.mid"
        run_process([musescore, "--no-synthesizer", "-o", str(midi), str(source)], log, timeout=120)
        if not midi.is_file() or midi.stat().st_size == 0:
            raise RuntimeError("MuseScoreからMIDIが出力されませんでした。MuseScoreを更新するか、MSCZをMuseScoreでMusicXMLに書き出してから読み込んでください。")
        created.append(midi)
        if make_project:
            project = outdir / f"{stem}_converted.mscz"
            run_process([musescore, "--no-synthesizer", "-o", str(project), str(source)], log, timeout=120)
            if project.is_file() and project.stat().st_size > 0:
                created.append(project)
            else:
                log("MSCZの書き出しを確認できませんでした。")
    else:
        if source.suffix.lower() in {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".omr"}:
            if not audiveris:
                raise RuntimeError("Audiveris が見つかりません。SETUP.md の手順で導入後、アプリを再起動してください。")
            pdftoppm = shutil.which("pdftoppm")
            if source.suffix.lower() == ".pdf" and pdftoppm:
                with tempfile.TemporaryDirectory(prefix="score_to_midi_pages_") as temp_name:
                    temp = Path(temp_name)
                    prefix = temp / "page"
                    run_process([pdftoppm, "-r", "300", "-png", str(source), str(prefix)], log)
                    raw_pages = sorted(temp.glob("page-*.png"), key=lambda p: int(p.stem.rsplit("-", 1)[-1]))
                    if not raw_pages:
                        raise RuntimeError("PDFからページ画像を作れませんでした。")
                    pages = []
                    for index, page in enumerate(raw_pages, 1):
                        clean = temp / f"clean-{index:04d}.png"
                        preprocess_image(page, clean)
                        pages.append(clean)
                    image_tempo = detect_tempo_hint(pages[0], find_program(["tesseract"]))
                    if image_tempo:
                        log(f"画像テンポ候補: {image_tempo[0]:g} quarter BPM ({image_tempo[1]})")
                    playlist = ET.Element("play-list")
                    for page in pages:
                        excerpt = ET.SubElement(playlist, "excerpt")
                        ET.SubElement(excerpt, "path").text = str(page)
                        ET.SubElement(excerpt, "sheets-selection").text = "1"
                    playlist_path = temp / f"{stem}_playlist.xml"
                    ET.ElementTree(playlist).write(playlist_path, encoding="utf-8", xml_declaration=True)
                    run_process([audiveris, "-batch", "-transcribe", "-export", "-output", str(outdir), "-playlist", str(playlist_path)], log)
                    compound = playlist_path.with_suffix(".omr")
                    run_process([audiveris, "-batch", "-transcribe", "-export", "-output", str(outdir), "--", str(compound)], log)
                    exported = sorted(temp.glob("*.mxl"))
                    if not exported:
                        raise RuntimeError("Audiverisが一時フォルダにMusicXMLを出力しませんでした。")
                    for index, score_file in enumerate(exported):
                        target = outdir / (f"{stem}.mxl" if index == 0 else f"{stem}_{index + 1}.mxl")
                        shutil.copy2(score_file, target)
            else:
                score_input = source
                if source.suffix.lower() in {".png", ".jpg", ".jpeg", ".bmp"}:
                    with tempfile.TemporaryDirectory(prefix="score_to_midi_image_") as temp_name:
                        clean = preprocess_image(source, Path(temp_name) / f"{stem}.png")
                        image_tempo = detect_tempo_hint(clean, find_program(["tesseract"]))
                        if image_tempo:
                            log(f"画像テンポ候補: {image_tempo[0]:g} quarter BPM ({image_tempo[1]})")
                        run_process([audiveris, "-batch", "-transcribe", "-export", "-output", str(outdir), "--", str(clean)], log)
                else:
                    run_process([audiveris, "-batch", "-transcribe", "-export", "-output", str(outdir), "--", str(score_input)], log)
            preferred = outdir / f"{stem}.mxl"
            candidates = sorted(outdir.glob(f"{stem}*.mxl"), key=lambda p: p.stat().st_mtime, reverse=True)
            if not candidates:
                candidates = sorted(outdir.glob("*.mxl"), key=lambda p: p.stat().st_mtime, reverse=True)
            if not candidates:
                raise RuntimeError("Audiveris は処理しましたが MusicXML が見つかりません。入力とログを確認してください。")
            musicxml = preferred if preferred.is_file() else candidates[0]
        else:
            musicxml = source
            if source.suffix.lower() in {".xml", ".musicxml"}:
                target = outdir / f"{stem}.musicxml"
                if source.resolve() != target.resolve():
                    shutil.copy2(source, target)
                musicxml = target
            elif source.suffix.lower() == ".mxl":
                target = outdir / source.name
                if source.resolve() != target.resolve():
                    shutil.copy2(source, target)
                musicxml = target
        midi = outdir / f"{stem}.mid"
        if image_tempo:
            log(f"画像OCRからテンポを補完: {image_tempo[0]:g} quarter BPM")
        report = convert_musicxml_to_midi(musicxml, midi, tempo_override=image_tempo)
        report["midi_file"] = midi.name
        created.extend([midi, musicxml])
        report_path = outdir / f"{stem}_theory_review.json"
        write_report(report, report_path)
        created.append(report_path)
        if make_project:
            if musescore:
                project = outdir / f"{stem}.mscz"
                try:
                    run_process([musescore, "--no-synthesizer", "-o", str(project), str(musicxml)], log, timeout=120)
                    if project.is_file() and project.stat().st_size > 0:
                        created.append(project)
                    else:
                        log("警告: MuseScoreプロジェクトの書き出しを確認できませんでした。MusicXMLをMuseScoreで開いて保存してください。")
                except Exception as exc:
                    log(f"警告: MIDIは作成済みですが、MSCZの書き出しに失敗しました: {exc}")
            else:
                log("MuseScoreが見つからないためMSCZは省略しました。MusicXMLはMuseScoreで開けます。")
    return created


class ScoreToMidiApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Score to MIDI | 楽譜をMIDIへ")
        self.geometry("780x570")
        self.musescore = find_program(["MuseScore4", "mscore", "musescore"])
        self.audiveris = find_program(["Audiveris", "audiveris"])
        self.source = tk.StringVar()
        self.output = tk.StringVar(value=str(OUT_DIR))
        self.project = tk.BooleanVar(value=False)
        self._build()
        self._status()

    def _build(self):
        frame = ttk.Frame(self, padding=16)
        frame.pack(fill=BOTH, expand=True)
        ttk.Label(frame, text="楽譜ファイル").grid(row=0, column=0, sticky="w")
        ttk.Entry(frame, textvariable=self.source).grid(row=1, column=0, sticky="ew", pady=(4, 10))
        ttk.Button(frame, text="ファイル選択…", command=self.pick_source).grid(row=1, column=1, padx=(8, 0))
        ttk.Label(frame, text="出力フォルダ").grid(row=2, column=0, sticky="w")
        ttk.Entry(frame, textvariable=self.output).grid(row=3, column=0, sticky="ew", pady=(4, 10))
        ttk.Button(frame, text="参照…", command=self.pick_output).grid(row=3, column=1, padx=(8, 0))
        ttk.Checkbutton(frame, text="MuseScoreプロジェクト（.mscz）も作成", variable=self.project).grid(row=4, column=0, sticky="w", pady=(0, 8))
        self.status = ttk.Label(frame, text="")
        self.status.grid(row=5, column=0, columnspan=2, sticky="w", pady=(0, 8))
        self.go = ttk.Button(frame, text="変換してMIDIを作成", command=self.start)
        self.go.grid(row=6, column=0, sticky="w", pady=(0, 10))
        ttk.Label(frame, text="進行状況").grid(row=7, column=0, sticky="w")
        self.logbox = tk.Text(frame, height=18, wrap="word", state="disabled")
        self.logbox.grid(row=8, column=0, columnspan=2, sticky="nsew")
        scroll = ttk.Scrollbar(frame, command=self.logbox.yview)
        scroll.grid(row=8, column=2, sticky="ns")
        self.logbox.configure(yscrollcommand=scroll.set)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(8, weight=1)

    def _status(self):
        self.status.configure(text=f"Audiveris: {'検出済み' if self.audiveris else '未検出'}　|　MuseScore: {'検出済み' if self.musescore else '未検出'}")

    def pick_source(self):
        f = filedialog.askopenfilename(filetypes=[("楽譜・MIDI", "*.pdf *.png *.jpg *.jpeg *.tif *.tiff *.bmp *.omr *.mxl *.musicxml *.xml *.mscz *.mscx *.mid *.midi"), ("すべてのファイル", "*.*")])
        if f: self.source.set(f)

    def pick_output(self):
        f = filedialog.askdirectory(initialdir=self.output.get())
        if f: self.output.set(f)

    def write_log(self, line):
        self.after(0, self._append_log, line)

    def _append_log(self, line):
        self.logbox.configure(state="normal")
        self.logbox.insert(END, line + "\n")
        self.logbox.see(END)
        self.logbox.configure(state="disabled")

    def start(self):
        source = Path(self.source.get().strip())
        if not source.is_file():
            messagebox.showerror("ファイルを選択してください", "変換する楽譜またはMIDIファイルを選んでください。")
            return
        self.go.configure(state="disabled")
        self.logbox.configure(state="normal"); self.logbox.delete("1.0", END); self.logbox.configure(state="disabled")
        def work():
            try:
                files = convert(source, Path(self.output.get()), self.audiveris, self.musescore, self.project.get(), self.write_log)
                self.write_log("完了: " + " / ".join(str(p) for p in files))
                self.after(0, lambda: messagebox.showinfo("変換完了", f"{len(files)} 個のファイルを作成しました。\n出力先: {self.output.get()}"))
            except Exception as exc:
                self.write_log("エラー: " + str(exc))
                self.after(0, lambda message=str(exc): messagebox.showerror("変換に失敗しました", message))
            finally:
                self.after(0, lambda: self.go.configure(state="normal"))
        threading.Thread(target=work, daemon=True).start()


def main():
    parser = argparse.ArgumentParser(description="楽譜画像・PDFからMusicXML/MIDIへの変換")
    parser.add_argument("input", nargs="?", help="入力ファイル")
    parser.add_argument("--output", type=Path, default=OUT_DIR, help="出力フォルダ")
    parser.add_argument("--no-project", action="store_true", help="MuseScoreプロジェクトを作らない")
    args = parser.parse_args()
    audiveris = find_program(["Audiveris", "audiveris"])
    musescore = find_program(["MuseScore4", "mscore", "musescore"])
    if args.input:
        try:
            files = convert(Path(args.input), args.output, audiveris, musescore, not args.no_project, print)
            for p in files: print(p)
        except Exception as exc:
            print(f"エラー: {exc}", file=sys.stderr); raise SystemExit(2)
    else:
        ScoreToMidiApp().mainloop()

if __name__ == "__main__":
    main()







