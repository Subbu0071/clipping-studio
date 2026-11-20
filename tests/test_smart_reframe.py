import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from clip_video import ClipError, create_clip, verify_output
from smart_reframe import (CropPoint, analyze_reframe, associate_face_tracks, clamp_crop,
                           crop_expression, crop_geometry, choose_subject, select_primary_track,
                           smooth_points, speech_activity_evidence, valid_detections, validate_plan)


class SmartReframeGeometryTests(unittest.TestCase):
    def test_geometry_and_clamping_keep_a_valid_nine_by_sixteen_crop(self):
        self.assertEqual(crop_geometry(1280, 720), (404, 720))
        self.assertEqual(crop_geometry(720, 1280), (720, 1280))
        self.assertEqual(clamp_crop(-20, 99, 404, 720, 1280, 720), (0, 0))
        self.assertEqual(clamp_crop(3000, 99, 404, 720, 1280, 720), (876, 0))

    def test_invalid_crop_or_point_is_rejected(self):
        with self.assertRaises(ClipError):
            clamp_crop(0, 0, 1000, 720, 320, 180)
        bad = {"mode": "subject_reframe", "source_width": 320, "source_height": 180,
               "crop_width": 100, "crop_height": 180,
               "points": [{"time": 0, "x": 230, "y": 0}]}
        with self.assertRaises(ClipError):
            validate_plan(bad)

    def test_smoothing_limits_motion_but_allows_a_scene_cut(self):
        points = [CropPoint(0, 0, 0, 1), CropPoint(1, 120, 0, 1)]
        self.assertEqual(smooth_points(points, max_step=30)[1].x, 30)
        self.assertEqual(smooth_points(points, max_step=30, scene_cuts={1})[1].x, 120)
        self.assertIn("if(lt(t,1.000)", crop_expression([{"time": 0, "x": 0}, {"time": 1, "x": 120}], "x"))

    def test_face_boxes_are_validated_and_subject_selection_is_stable(self):
        faces = valid_detections([(-1, 0, 20, 20), (10, 5, 40, 40), (280, 5, 50, 30), (10, 5, 0, 20)], 320, 180)
        self.assertEqual(faces, [(10, 5, 40, 40)])
        choices = [(20, 10, 30, 30), (180, 10, 60, 60)]
        self.assertEqual(choose_subject(choices), choices[1])
        self.assertEqual(choose_subject(choices, previous=choices[0]), choices[0])

    def test_left_center_and_right_faces_produce_bounded_crop_centers(self):
        crop_w, crop_h = crop_geometry(1280, 720)
        for face_x, expected_x in ((0, 0), (620, 448), (1180, 876)):
            face = valid_detections([(face_x, 220, 60, 60)], 1280, 720)[0]
            center = face[0] + face[2] // 2
            crop_x, crop_y = clamp_crop(center - crop_w // 2, 220 - crop_h // 2, crop_w, crop_h, 1280, 720)
            self.assertEqual((crop_x, crop_y), (expected_x, 0))

    def test_opencv_cascade_loads_when_available(self):
        try:
            import cv2
        except ImportError:
            self.skipTest("OpenCV is optional outside the project venv")
        cascade = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
        self.assertTrue(cascade.is_file())
        self.assertFalse(cv2.CascadeClassifier(str(cascade)).empty())

    def test_tracks_are_stable_through_multiple_faces_and_short_occlusion(self):
        tracks, next_id = associate_face_tracks([], [(20, 30, 50, 50), (220, 30, 70, 70)], 320, 180)
        self.assertEqual(len(tracks), 2)
        selected = select_primary_track(tracks)
        selected_id = selected["id"]
        tracks, next_id = associate_face_tracks(tracks, [(24, 31, 50, 50), (224, 31, 70, 70)], 320, 180, next_id)
        self.assertEqual(select_primary_track(tracks, selected_id)["id"], selected_id)
        tracks, next_id = associate_face_tracks(tracks, [(28, 31, 50, 50)], 320, 180, next_id)
        self.assertEqual(select_primary_track(tracks, selected_id)["id"], selected_id)

    def test_invalid_boxes_and_scene_reset_do_not_preserve_identity(self):
        tracks, next_id = associate_face_tracks([], [(20, 20, 40, 40), (-1, 2, 4, 4)], 320, 180)
        self.assertEqual(len(tracks), 1)
        original = tracks[0]["id"]
        reset, _ = associate_face_tracks([], [(220, 20, 40, 40)], 320, 180, next_id)
        self.assertNotEqual(reset[0]["id"], original)


class SmartReframeIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.source = self.root / "off_center.mp4"
        command = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "color=c=red:s=320x180:r=10:d=1",
            "-f", "lavfi", "-i", "color=c=blue:s=320x180:r=10:d=1",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map", "[v]", "-map", "2:a", "-shortest", "-c:v", "libx264", "-c:a", "aac", str(self.source),
        ]
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_no_detector_is_an_honest_center_fallback(self):
        with mock.patch("smart_reframe._opencv_detector", return_value=None):
            plan = analyze_reframe(self.source, start=0.25, duration=1.5, sample_fps=2, max_samples=4)
        self.assertEqual(plan["mode"], "center_fallback")
        self.assertTrue(plan["fallback"])
        self.assertTrue(plan["center_fallback"])
        self.assertFalse(plan["face_detected"])
        self.assertFalse(plan["tracking_applied"])
        self.assertIn("unavailable", plan["reason"].lower())
        self.assertFalse(plan["active_speaker_evidence"]["available"])
        self.assertLessEqual(len(plan["points"]), 4)
        validate_plan(plan)

    def test_audio_presence_is_not_misrepresented_as_speech_evidence(self):
        evidence = speech_activity_evidence(self.source)
        self.assertFalse(evidence["available"])
        self.assertIn("not treated as speech", evidence["reason"])

    def test_dynamic_crop_renders_a_time_aligned_trajectory_with_audio(self):
        output = self.root / "reframed.mp4"
        plan = {
            "mode": "subject_reframe", "fallback": False, "reason": None,
            "source_width": 320, "source_height": 180, "crop_width": 100, "crop_height": 180,
            "points": [{"time": 0, "x": 0, "y": 0, "confidence": 1}, {"time": 1, "x": 220, "y": 0, "confidence": 1}],
        }
        create_clip(SimpleNamespace(input=self.source, start=0, duration=2, output=output, framing_plan=plan))
        verify_output(output, 2)
        streams = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(output)], capture_output=True, text=True, check=True)
        self.assertIn("audio", streams.stdout)
        def pixel(at):
            frame = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", str(at), "-i", str(output), "-frames:v", "1", "-vf", "scale=1:1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True)
            return tuple(frame.stdout[:3])
        early, late = pixel(0.2), pixel(1.4)
        self.assertGreater(early[0], early[2])
        self.assertGreater(late[2], late[0])


if __name__ == "__main__":
    unittest.main()
