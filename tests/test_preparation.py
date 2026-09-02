import importlib.util
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path


SCRIPT = Path(__file__).parents[1] / "cantamus_optimize.py"
SPEC = importlib.util.spec_from_file_location("cantamus_prepare", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


def part(part_id: str, name: str, hidden_rest_case: str = "") -> str:
    if hidden_rest_case == "extra":
        notes = """
          <note><pitch><step>C</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>half</type></note>
          <note print-object="no"><rest/><duration>1</duration><voice>1</voice><type>16th</type></note>
        """
    elif hidden_rest_case == "required":
        notes = """
          <note><pitch><step>C</step><octave>4</octave></pitch><duration>7</duration><voice>1</voice><type>half</type></note>
          <note print-object="no"><rest/><duration>1</duration><voice>1</voice><type>16th</type></note>
        """
    else:
        notes = "".join(
            "<note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration>"
            "<voice>1</voice><type>quarter</type></note>"
            for _ in range(4)
        )
    swing = (
        '<direction><direction-type><words>con swing</words></direction-type></direction>'
        if part_id == "P1" and not hidden_rest_case
        else ""
    )
    clef = (
        "<clef><sign>G</sign><line>2</line><clef-octave-change>-1</clef-octave-change></clef>"
        if name.casefold() == "tenor"
        else "<clef><sign>G</sign><line>2</line></clef>"
    )
    return f"""
      <part id="{part_id}"><measure number="1">
        <attributes><divisions>4</divisions><time><beats>{'2' if hidden_rest_case else '4'}</beats><beat-type>4</beat-type></time>{clef}</attributes>
        {swing}{notes}
      </measure></part>
    """


def score(parts: list[tuple[str, str, str]]) -> ET.Element:
    part_list = "".join(
        f'<score-part id="{part_id}"><part-name>{name}</part-name>'
        f'<score-instrument id="{part_id}-I1"><instrument-name>Voice</instrument-name>'
        f'<instrument-sound>keyboard.piano</instrument-sound></score-instrument></score-part>'
        for part_id, name, _ in parts
    )
    bodies = "".join(part(part_id, name, case) for part_id, name, case in parts)
    return ET.fromstring(f"<score-partwise><part-list>{part_list}</part-list>{bodies}</score-partwise>")


class PreparationRulesTest(unittest.TestCase):
    def test_musescore_mxl_is_read_from_its_declared_rootfile(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "score.mxl"
            with zipfile.ZipFile(source, "w") as archive:
                archive.writestr(
                    "META-INF/container.xml",
                    '<container><rootfiles><rootfile full-path="score.xml"/></rootfiles></container>',
                )
                archive.writestr(
                    "score.xml",
                    '<score-partwise><part-list/><part id="P1"><measure number="1"/></part></score-partwise>',
                )
            root = MODULE.parse_tree(source).getroot()
            self.assertEqual(root.tag, "score-partwise")
            self.assertEqual(root.find("part/measure").get("number"), "1")

    def test_dc_al_fine_is_unfolded_and_stops_at_fine_on_second_pass(self):
        measures = ET.fromstring("""
          <part>
            <measure number="1"/><measure number="2"/>
            <measure number="3"><direction><direction-type><words>Fine</words></direction-type><sound fine="yes"/></direction></measure>
            <measure number="4"/>
            <measure number="5"><direction><direction-type><words>D.C. al Fine</words></direction-type><sound dacapo="yes"/></direction></measure>
          </part>
        """).findall("measure")
        playback = MODULE.build_playback_order(measures)
        self.assertEqual([item.source_index for item in playback], [0, 1, 2, 3, 4, 0, 1, 2])
        self.assertEqual([item.repeat_pass for item in playback], [1, 1, 1, 1, 1, 2, 2, 2])

    def test_ds_is_unfolded_from_the_segno(self):
        measures = ET.fromstring("""
          <part>
            <measure number="1"/>
            <measure number="2"><direction><direction-type><segno/></direction-type><sound segno="S1"/></direction></measure>
            <measure number="3"/><measure number="4"/>
            <measure number="5"><direction><direction-type><words>D.S.</words></direction-type><sound dalsegno="S1"/></direction></measure>
          </part>
        """).findall("measure")
        playback = MODULE.build_playback_order(measures)
        self.assertEqual([item.source_index for item in playback], [0, 1, 2, 3, 4, 1, 2, 3, 4])

    def test_conflicting_sibelius_lyric_fragments_are_resolved(self):
        note = ET.fromstring("""
          <note><lyric number="part1verse1"><text>l</text></lyric>
          <lyric number="part1verse1"><text>a</text></lyric></note>
        """)
        stats = MODULE.TransformStats()
        MODULE.choose_single_lyric(note, 1, stats)
        self.assertEqual(note.findtext("lyric/text"), "a")
        self.assertEqual(len(note.findall("lyric")), 1)
        self.assertEqual(stats.conflicting_lyrics_resolved, 1)

    def test_swing_mark_in_one_part_converts_all_parts_and_sets_compound_tempo(self):
        root = score([("P1", "soprano", ""), ("P2", "tenor", "")])
        self.assertEqual(MODULE.convert_marked_swing(root), 1)
        self.assertEqual(
            [(time.findtext("beats"), time.findtext("beat-type")) for time in root.findall(".//time")],
            [("12", "8"), ("12", "8")],
        )
        self.assertTrue(MODULE.ensure_initial_tempo(root, 100))
        metronome = root.find(".//metronome")
        self.assertIsNotNone(metronome.find("beat-unit-dot"))
        self.assertEqual(metronome.findtext("per-minute"), "100")
        self.assertEqual(root.find(".//sound").get("tempo"), "150.0")
        for score_part in root.findall("part"):
            self.assertEqual(sum(map(int, [x.text for x in score_part.findall(".//duration")])), 24)

    def test_swing_can_be_confirmed_when_exporter_omits_the_words(self):
        root = score([("P2", "tenor", "")])
        self.assertFalse(root.findall(".//words"))
        self.assertEqual(MODULE.convert_marked_swing(root, force=True), 1)
        self.assertEqual(root.findtext(".//time/beats"), "12")
        self.assertEqual(root.findtext(".//time/beat-type"), "8")

    def test_hidden_rest_is_removed_only_when_it_is_provably_extra(self):
        root = score([("P1", "soprano", "extra"), ("P2", "alto", "required")])
        self.assertEqual(MODULE.repair_hidden_rests(root), (1, 1))
        self.assertEqual(len(root.findall("part[1]//rest")), 0)
        required = root.find("part[2]//note[rest]")
        self.assertIsNotNone(required)
        self.assertIsNone(required.get("print-object"))

    def test_divisi_forwards_are_rewritten_as_explicit_rests(self):
        root = ET.fromstring("""
          <score-partwise><part-list><score-part id="P1"><part-name>Alto</part-name></score-part></part-list>
          <part id="P1"><measure number="1">
            <attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
            <note><pitch><step>C</step><octave>4</octave></pitch><duration>16</duration><voice>1</voice><type>whole</type></note>
            <backup><duration>16</duration></backup>
            <forward><duration>4</duration></forward>
            <note><pitch><step>E</step><octave>4</octave></pitch><duration>12</duration><voice>2</voice><type>half</type><dot/></note>
          </measure></part></score-partwise>
        """)
        self.assertEqual(MODULE.normalize_divisi_notation(root), (1, 0))
        self.assertFalse(root.findall(".//forward"))
        rest = root.find(".//note[rest]")
        self.assertEqual(rest.findtext("duration"), "4")
        self.assertEqual(rest.findtext("voice"), "2")
        self.assertEqual(MODULE.audit(root)["incomplete_divisi_voices"], [])

    def test_two_note_chords_are_rewritten_as_two_complete_voices(self):
        root = ET.fromstring("""
          <score-partwise><part-list><score-part id="P1"><part-name>Alto</part-name></score-part></part-list>
          <part id="P1"><measure number="1">
            <attributes><divisions>4</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>
            <note><pitch><step>C</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>half</type><lyric><text>la</text></lyric></note>
            <note><chord/><pitch><step>E</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>half</type></note>
            <note><pitch><step>G</step><octave>4</octave></pitch><duration>8</duration><voice>1</voice><type>half</type><lyric><text>luz</text></lyric></note>
          </measure></part></score-partwise>
        """)
        self.assertEqual(MODULE.normalize_divisi_notation(root), (0, 1))
        self.assertFalse(root.findall(".//chord"))
        self.assertEqual(
            MODULE.note_duration_by_voice(root.find("part/measure")),
            {"1": 16, "2": 16},
        )
        voice_two = [note for note in root.findall(".//note") if note.findtext("voice") == "2"]
        self.assertEqual([note.findtext("pitch/step") for note in voice_two], ["C", "G"])
        self.assertEqual([note.findtext("lyric/text") for note in voice_two], ["la", "luz"])

    def test_vocal_identity_fix_preserves_display_name_and_pitch(self):
        root = score([("P1", "tenor", ""), ("P2", "bajo", "")])
        before = [node.text for node in root.findall(".//pitch/octave")]
        self.assertGreaterEqual(MODULE.normalize_vocal_parts(root), 1)
        self.assertEqual([node.text for node in root.findall(".//pitch/octave")], before)
        names = root.findall("part-list/score-part/part-name")
        self.assertEqual([name.text for name in names], ["tenor", "Bass"])
        self.assertIsNone(names[0].get("print-object"))
        self.assertIsNone(names[1].get("print-object"))
        self.assertEqual(
            [node.text for node in root.findall(".//instrument-sound")],
            ["keyboard.piano", "voice.bass"],
        )

    def test_tenor_pitch_is_raised_when_g8_would_put_it_below_bass(self):
        root = score([("P1", "tenor", ""), ("P2", "bajo", "")])
        before = [int(node.text) for node in root.findall("part[1]//pitch/octave")]
        repaired = MODULE.repair_tenor_octave(root)
        after = [int(node.text) for node in root.findall("part[1]//pitch/octave")]
        self.assertEqual(repaired, len(before))
        self.assertEqual(after, [value + 1 for value in before])


if __name__ == "__main__":
    unittest.main()
