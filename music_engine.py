from __future__ import annotations

import json
import math
import re
import struct
import zipfile
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

PPQ = 480
STEPS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
NOTE_LENGTH = {"maxima": 32, "long": 16, "breve": 8, "whole": 4, "half": 2, "quarter": 1, "eighth": 0.5, "16th": 0.25, "32nd": 0.125, "64th": 0.0625, "128th": 0.03125, "256th": 0.015625}
MAJOR_PROFILE = [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88]
MINOR_PROFILE = [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17]
PITCH_NAMES = ["C", "C♯/D♭", "D", "D♯/E♭", "E", "F", "F♯/G♭", "G", "G♯/A♭", "A", "A♯/B♭", "B"]
TEMPO_WORDS = {
    "grave": (35, 48), "largo": (40, 60), "larghetto": (60, 66), "lento": (45, 60),
    "adagio": (66, 76), "adagietto": (70, 85), "andante": (76, 108), "andantino": (80, 110),
    "moderato": (108, 120), "allegretto": (98, 116), "allegro": (120, 168),
    "vivace": (140, 176), "vivacissimo": (160, 184), "presto": (168, 200), "prestissimo": (200, 220),
    "maestoso": (80, 104), "largo assai": (35, 55), "molto allegro": (144, 184),
}


def lname(node: ET.Element) -> str:
    return node.tag.rsplit("}", 1)[-1]


def child(node: ET.Element, name: str) -> ET.Element | None:
    return next((e for e in node if lname(e) == name), None)


def value(node: ET.Element, name: str, default: str = "") -> str:
    e = child(node, name)
    return e.text.strip() if e is not None and e.text else default


def read_musicxml(path: Path) -> ET.Element:
    if path.suffix.lower() == ".mxl":
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            container = ET.fromstring(archive.read("META-INF/container.xml"))
            root_path = next((n.attrib.get("full-path") for n in container.iter() if lname(n) == "rootfile"), None)
            member = root_path or next((n for n in names if n.lower().endswith((".xml", ".musicxml")) and "meta-inf" not in n.lower()), None)
            if not member:
                raise ValueError("圧縮MusicXMLに楽譜データがありません。")
            return ET.fromstring(archive.read(member))
    return ET.parse(path).getroot()


def _tempo_words(words: str) -> tuple[float, str] | None:
    low = words.lower().replace("–", "-").replace("—", "-")
    full_unit = re.search(r"(?P<unit>dotted\s+whole|whole|dotted\s+half|half|dotted\s+quarter|quarter|dotted\s+eighth|eighth|dotted\s+16th|16th)\s*(?:note)?\s*=\s*(?P<bpm>\d{2,3})\b", low)
    if full_unit:
        unit_name = full_unit.group("unit").replace("dotted ", "")
        factor = {"whole": 4.0, "half": 2.0, "quarter": 1.0, "eighth": 0.5, "16th": 0.25}[unit_name]
        if full_unit.group("unit").startswith("dotted "):
            factor *= 1.5
        bpm = float(full_unit.group("bpm")) * factor
        return bpm, f"数値テンポ指示 ({full_unit.group('unit')} note converted to quarter BPM)"
    match = re.search(r"(?P<unit>[a-z]{0,5}\.?)\s*=\s*(?P<bpm>\d{2,3})\b", low)
    if match:
        bpm = float(match.group("bpm"))
        unit = match.group("unit").strip()
        if unit.endswith(".") and len(unit) <= 3 and unit[:1] in {"g", "d", "j", "h"}:
            bpm *= 3
            return bpm, f"数値テンポ指示 (dotted-half glyph={int(match.group('bpm'))} converted to quarter BPM)"
        if unit in {"h", "g", "d"}:
            bpm *= 2
            return bpm, f"数値テンポ指示 (half-note glyph={int(match.group('bpm'))} converted to quarter BPM)"
        # MuseScore/Audiveris commonly OCR a filled quarter-note glyph as J.
        return bpm, f"数値テンポ指示 (quarter-note glyph={int(match.group('bpm'))})"
    for word in sorted(TEMPO_WORDS, key=len, reverse=True):
        if re.search(r"(?<![a-z])" + re.escape(word) + r"(?![a-z])", low):
            lo, hi = TEMPO_WORDS[word]
            return (lo + hi) / 2, f"速度標語「{word.title()}」の代表値"
    return None


def _quarter_bpm(per_minute: str, beat_unit: str, dots: int) -> float | None:
    try:
        bpm = float(per_minute)
    except (ValueError, TypeError):
        return None
    unit = NOTE_LENGTH.get(beat_unit.lower())
    if not unit:
        return bpm
    dot_factor = sum(0.5 ** i for i in range(dots + 1))
    return bpm * unit * dot_factor


def _tempo_at_direction(direction: ET.Element) -> tuple[float, str] | None:
    sound = child(direction, "sound")
    sound_bpm = None
    if sound is not None and sound.attrib.get("tempo"):
        try:
            sound_bpm = float(sound.attrib["tempo"])
        except ValueError:
            pass
    for d_type in (e for e in direction if lname(e) == "direction-type"):
        metro = child(d_type, "metronome")
        if metro is not None:
            beat_unit = value(metro, "beat-unit", "quarter")
            per_minute = value(metro, "per-minute")
            dots = sum(1 for e in metro if lname(e) == "beat-unit-dot")
            tempo = _quarter_bpm(per_minute, beat_unit, dots)
            if tempo:
                unit_text = "付点" if dots else ""
                source = f"メトロノーム記号({unit_text}{beat_unit}={per_minute}; 四分音符換算)"
                return tempo, source
        words = child(d_type, "words")
        if words is not None and words.text:
            found = _tempo_words(words.text)
            if found:
                return found
    if sound_bpm is not None:
        return sound_bpm, "MusicXML sound tempo (quarter BPM)"
    return None


def _vlq(value: int) -> bytes:
    value = max(0, int(value))
    buf = [value & 0x7F]
    value >>= 7
    while value:
        buf.insert(0, (value & 0x7F) | 0x80)
        value >>= 7
    return bytes(buf)


def _meta(kind: int, data: bytes = b"") -> bytes:
    return bytes((0xFF, kind)) + _vlq(len(data)) + data


def _make_track(events: list[tuple[int, int, bytes]]) -> bytes:
    events.sort(key=lambda x: (x[0], x[1]))
    body = bytearray()
    last = 0
    for tick, _priority, payload in events:
        tick = max(last, int(tick))
        body.extend(_vlq(tick - last))
        body.extend(payload)
        last = tick
    body.extend(b"\x00\xff\x2f\x00")
    return b"MTrk" + struct.pack(">I", len(body)) + body


def _key_label(tonic: int, mode: str) -> str:
    return f"{PITCH_NAMES[tonic]} {mode}"


def _key_hypotheses(histogram: list[float]) -> list[dict]:
    if sum(histogram) == 0:
        return []
    mean_h = sum(histogram) / 12
    centered_h = [x - mean_h for x in histogram]
    norm_h = math.sqrt(sum(x*x for x in centered_h)) or 1
    scored = []
    for mode, profile in (("major", MAJOR_PROFILE), ("minor", MINOR_PROFILE)):
        for tonic in range(12):
            rotated = profile[-tonic:] + profile[:-tonic] if tonic else profile[:]
            centered_p = [x - sum(rotated)/12 for x in rotated]
            norm_p = math.sqrt(sum(x*x for x in centered_p)) or 1
            corr = sum(a*b for a, b in zip(centered_h, centered_p)) / (norm_h * norm_p)
            scored.append((corr, tonic, mode))
    scored.sort(reverse=True)
    return [{"key": _key_label(t, m), "correlation": round(c, 4)} for c, t, m in scored[:5]]


def convert_musicxml_to_midi(path: Path, midi_path: Path, tempo_override: tuple[float, str] | None = None) -> dict:
    root = read_musicxml(path)
    score_parts = {p.attrib.get("id", ""): p for p in root.iter() if lname(p) == "score-part"}
    part_names = {pid: value(p, "part-name", pid or "Part") for pid, p in score_parts.items()}
    programs = {}
    for pid, score_part in score_parts.items():
        midi_instrument = next((e for e in score_part.iter() if lname(e) == "midi-instrument"), None)
        raw_program = int(value(midi_instrument, "midi-program", "1") or 1) if midi_instrument is not None else 1
        programs[pid] = max(0, min(127, raw_program - 1))
    parts = [p for p in root if lname(p) == "part"]
    tempo_events: dict[Fraction, tuple[float, str]] = {}
    global_notes: list[dict] = []
    part_data = []
    explicit_keys, explicit_meters = [], []
    explicit_key_events, explicit_meter_events = [], []
    histogram = [0.0] * 12
    warnings = []
    tick_scale = Fraction(PPQ, 1)

    for part_index, part in enumerate(parts):
        pid = part.attrib.get("id", "")
        name = part_names.get(pid, pid or f"Part {part_index + 1}")
        divisions = 1
        beats, beat_type = 4, 4
        key_fifths, key_mode = 0, "major"
        transpose = 0
        measure_start = Fraction(0)
        notes: list[dict] = []
        bar_warnings = []
        part_meters = []
        section_histograms = defaultdict(lambda: [0.0] * 12)
        part_key_events = []
        accidental_count = 0
        tuplet_count = 0
        program = programs.get(pid, 0)
        open_ties: dict[tuple[str, int], dict] = {}
        measure_count = 0
        slot = part_index % 15
        channel = slot if slot < 9 else slot + 1

        for measure_index, measure in enumerate(e for e in part if lname(e) == "measure"):
            measure_count += 1
            cursor = Fraction(0)
            max_cursor = Fraction(0)
            last_onset = Fraction(0)
            last_voice = "1"
            attrs = child(measure, "attributes")
            if attrs is not None:
                if value(attrs, "divisions"):
                    divisions = max(1, int(value(attrs, "divisions")))
                key = child(attrs, "key")
                if key is not None:
                    key_fifths = int(value(key, "fifths", "0") or 0)
                    key_mode = value(key, "mode", "major")
                    key_label = _key_label((7*key_fifths) % 12, key_mode)
                    explicit_keys.append(key_label)
                    part_key_events.append({"measure": measure_index + 1, "key": key_label})
                    explicit_key_events.append({"part": name, "measure": measure_index + 1, "key": key_label})
                time = child(attrs, "time")
                if time is not None and value(time, "beats") and value(time, "beat-type"):
                    try:
                        beats, beat_type = int(value(time, "beats")), int(value(time, "beat-type"))
                        meter_label = f"{beats}/{beat_type}"
                        explicit_meters.append(meter_label)
                        part_meters.append(meter_label)
                        explicit_meter_events.append({"part": name, "measure": measure_index + 1, "meter": meter_label})
                    except ValueError:
                        pass
                trans = child(attrs, "transpose")
                if trans is not None:
                    transpose = int(value(trans, "chromatic", "0") or 0) + 12*int(value(trans, "octave-change", "0") or 0)

            for item in measure:
                tag = lname(item)
                if tag == "backup":
                    cursor -= Fraction(int(value(item, "duration", "0") or 0), divisions)
                    cursor = max(Fraction(0), cursor)
                    continue
                if tag == "forward":
                    cursor += Fraction(int(value(item, "duration", "0") or 0), divisions)
                    max_cursor = max(max_cursor, cursor)
                    continue
                if tag == "direction":
                    tempo = _tempo_at_direction(item)
                    if tempo:
                        offset = int(value(item, "offset", "0") or 0)
                        at = measure_start + cursor + Fraction(offset, divisions)
                        # A numeric metronome indication outranks a nearby verbal marking.
                        previous = tempo_events.get(at)
                        if previous is None or "速度標語" in previous[1] or tempo[1] != "速度標語" and previous[1] != "メトロノーム記号":
                            tempo_events[at] = (tempo[0], tempo[1])
                    continue
                if tag != "note":
                    continue
                is_grace = child(item, "grace") is not None
                dur = Fraction(int(value(item, "duration", "0") or 0), divisions)
                if dur <= 0:
                    dur = Fraction(1, 8)  # grace notes keep a small, audible duration
                is_chord = child(item, "chord") is not None
                voice = value(item, "voice", "1")
                onset = last_onset if is_chord and voice == last_voice else cursor
                if not is_chord:
                    last_onset, last_voice = cursor, voice
                max_cursor = max(max_cursor, cursor, onset + (Fraction(0) if is_grace else dur))
                if child(item, "rest") is not None:
                    if not is_chord and not is_grace:
                        cursor += dur
                    continue
                pitch = child(item, "pitch")
                if pitch is None:
                    if not is_chord and not is_grace:
                        cursor += dur
                    continue
                step = value(pitch, "step", "C").upper()
                octave = int(value(pitch, "octave", "4") or 4)
                alter = float(value(pitch, "alter", "0") or 0)
                midi_pitch = int(round(12*(octave + 1) + STEPS.get(step, 0) + alter + transpose))
                midi_pitch = max(0, min(127, midi_pitch))
                pitch_pc = midi_pitch % 12
                histogram[pitch_pc] += float(dur)
                section_histograms[measure_index // 8][pitch_pc] += float(dur)
                explicit_acc = child(item, "accidental")
                if explicit_acc is not None:
                    accidental_count += 1
                if child(item, "time-modification") is not None:
                    tuplet_count += 1
                tie_types = {e.attrib.get("type", "") for e in item if lname(e) == "tie"}
                tie_types |= {e.attrib.get("type", "") for e in item.iter() if lname(e) == "tied"}
                tie_key = (voice, midi_pitch)
                end = onset + dur
                if "stop" in tie_types and tie_key in open_ties:
                    token = open_ties[tie_key]
                    token["end"] = max(token["end"], end + measure_start)
                    if "start" not in tie_types:
                        open_ties.pop(tie_key, None)
                else:
                    token = {"pitch": midi_pitch, "start": onset + measure_start, "end": end + measure_start,
                             "voice": voice, "channel": channel, "part": name, "part_index": part_index}
                    notes.append(token)
                    if "start" in tie_types:
                        open_ties[tie_key] = token
                if not is_chord and not is_grace:
                    cursor += dur
            max_cursor = max(max_cursor, cursor)
            nominal = Fraction(beats*4, beat_type)
            actual = max_cursor
            if beat_type > 0 and not measure.attrib.get("implicit") and abs(float(actual - nominal)) > 0.26 and measure_index not in (0,):
                bar_warnings.append({"measure": measure_index + 1, "expected_quarters": float(nominal), "found_quarters": round(float(actual), 3)})
            measure_start += actual if actual > 0 else nominal

        for token in notes:
            global_notes.append(token)
        pitches = [n["pitch"] for n in notes]
        tonal_sections = []
        for section_index, section_hist in sorted(section_histograms.items()):
            hypotheses = _key_hypotheses(section_hist)
            if hypotheses:
                margin = hypotheses[0]["correlation"] - hypotheses[1]["correlation"]
                confidence = "high" if margin >= 0.08 else "medium" if margin >= 0.035 else "low"
                tonal_sections.append({"measures": [section_index*8 + 1, min((section_index+1)*8, measure_count)],
                                       "key": hypotheses[0]["key"], "confidence": confidence,
                                       "alternatives": hypotheses[1:3]})
        part_data.append({"name": name, "measures": measure_count, "notes": len(notes),
                          "range": [min(pitches), max(pitches)] if pitches else None,
                          "key_signature_hypotheses": [], "tonal_sections": tonal_sections,
                          "explicit_key_events": part_key_events, "meters": sorted(set(part_meters)),
                          "explicit_accidentals": accidental_count, "tuplet_notes": tuplet_count,
                          "midi_program": program, "irregular_measures": bar_warnings[:20]})

    for pdata in part_data:
        mismatches = Counter((bar["expected_quarters"], bar["found_quarters"]) for bar in pdata["irregular_measures"])
        repeated = mismatches.most_common(1)
        pdata["recurring_rhythm_mismatch"] = None
        if repeated and repeated[0][1] >= 3:
            (expected, found), count = repeated[0]
            candidates = {2.0: ["2/4", "2/2"], 3.0: ["3/4", "6/8"], 4.0: ["4/4", "2/2"], 6.0: ["6/4", "12/8"]}.get(found, [])
            pdata["recurring_rhythm_mismatch"] = {"count": count, "declared_quarters": expected,
                                                   "recurring_quarters": found, "possible_meters": candidates}
            warnings.append(f"{pdata['name']}: {count}小節で記譜拍子の長さと実音符の小節長が一致しません。拍子記号の読み違い候補: {' / '.join(candidates) or '要確認'}。")
        pdata["key_signature_hypotheses"] = []

    key_hypotheses = _key_hypotheses(histogram)
    for pdata in part_data:
        pdata["key_signature_hypotheses"] = key_hypotheses[:3]
    if tempo_override and "音価を判定できず" in tempo_override[1]:
        warnings.append("画像OCRでテンポ数値は読めましたが、拍の音価は判定できません。BPMの換算を譜面と照合してください。")
    if tempo_override:
        initial = tempo_events.get(Fraction(0))
        if initial is None or "速度標語" in initial[1]:
            tempo_events[Fraction(0)] = tempo_override
    if not tempo_events:
        tempo_events[Fraction(0)] = (120.0, "既定値（楽譜内に速度指示なし）")
        warnings.append("楽譜画像/XMLから速度指示を読み取れませんでした。MIDIには120 BPMを明示しました。")
    tempos = [{"quarter_bpm": round(bpm, 2), "source": source, "quarter_offset": float(at)}
              for at, (bpm, source) in sorted(tempo_events.items())]
    if part_data and key_hypotheses:
        top = key_hypotheses[0]
        margin = top["correlation"] - key_hypotheses[1]["correlation"]
        confidence = "high" if margin >= 0.08 else "medium" if margin >= 0.035 else "low"
        if confidence == "low":
            warnings.append("調性候補が拮抗しています。短調/長調の相対調、旋法、転調を含む可能性があるため、推定調は参考値です。")
        key_result = {**top, "confidence": confidence, "alternatives": key_hypotheses[1:5]}
    else:
        key_result = None

    # Recognize simultaneous pitch-class sets as candidate sonorities; this is a review aid, not a forced chord label.
    verticals = defaultdict(set)
    for note in global_notes:
        verticals[note["start"]].add(note["pitch"] % 12)
    chord_templates = [("dominant7", {0,4,7,10}), ("major7", {0,4,7,11}), ("minor7", {0,3,7,10}),
                       ("half-diminished7", {0,3,6,10}), ("diminished7", {0,3,6,9}),
                       ("minor-major7", {0,3,7,11}), ("major", {0,4,7}), ("minor", {0,3,7}),
                       ("diminished", {0,3,6}), ("augmented", {0,4,8}), ("sus2", {0,2,7}), ("sus4", {0,5,7})]
    chord_counts = Counter()
    for pcs in verticals.values():
        if len(pcs) < 3 or len(pcs) > 6:
            continue
        candidates = []
        for root_pc in pcs:
            intervals = {(pc-root_pc) % 12 for pc in pcs}
            for quality, template in chord_templates:
                if template.issubset(intervals):
                    candidates.append((len(template), f"{PITCH_NAMES[root_pc]} {quality}"))
        if candidates:
            chord_counts[max(candidates, key=lambda c: c[0])[1]] += 1
    chord_hypotheses = [{"chord": chord, "occurrences": count} for chord, count in chord_counts.most_common(12)]

    tempo_track = [(0, -2, _meta(0x03, b"Tempo / markers"))]
    for at, (bpm, _source) in tempo_events.items():
        bpm = min(999.0, max(1.0, bpm))
        micros = int(round(60_000_000 / bpm))
        tempo_track.append((int(at*tick_scale), 0, _meta(0x51, micros.to_bytes(3, "big"))))
    tracks = [_make_track(tempo_track)]
    for pdata, part_index in zip(part_data, range(len(part_data))):
        slot = part_index % 15
        channel = slot if slot < 9 else slot + 1
        ev = [(0, -3, _meta(0x03, pdata["name"].encode("utf-8")[:127])),
              (0, -2, bytes((0xC0 | channel, pdata.get("midi_program", 0))))]
        for note in (n for n in global_notes if n["part_index"] == part_index):
            start = int(note["start"]*tick_scale)
            end = max(start + 1, int(note["end"]*tick_scale))
            ch = note["channel"]
            ev.append((start, 1, bytes((0x90 | ch, note["pitch"], 88))))
            ev.append((end, 0, bytes((0x80 | ch, note["pitch"], 0))))
        tracks.append(_make_track(ev))
    midi_path.parent.mkdir(parents=True, exist_ok=True)
    midi = b"MThd" + struct.pack(">IHHH", 6, 1, len(tracks), PPQ) + b"".join(tracks)
    midi_path.write_bytes(midi)

    report = {"title": value(root, "work-title") or value(root, "movement-title") or path.stem,
              "parts": part_data, "measures": max((p["measures"] for p in part_data), default=0),
              "note_count": len(global_notes), "explicit_keys": sorted(set(explicit_keys)),
              "explicit_key_events": explicit_key_events, "key_estimate": key_result,
              "meter_changes": sorted(set(explicit_meters)), "explicit_meter_events": explicit_meter_events,
              "tempos": tempos, "explicit_accidentals": sum(p["explicit_accidentals"] for p in part_data),
              "tuplet_notes": sum(p["tuplet_notes"] for p in part_data),
              "chord_hypotheses": chord_hypotheses, "warnings": warnings}
    return report


def write_report(report: dict, target: Path) -> None:
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")




