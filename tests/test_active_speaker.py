import unittest

from core.active_speaker import (AudioActivityAnalyzer, EvidenceConfig,
                                 SpeakerEvidenceFusion, VisualSpeechMotionAnalyzer,
                                 evaluate_predictions)


class ExperimentalSpeakerEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.config = EvidenceConfig(minimum_observations=3, minimum_score=.6, minimum_margin=.2)
        self.fusion = SpeakerEvidenceFusion(self.config)

    def audio(self, active=True):
        return AudioActivityAnalyzer(self.config).analyze(2.0, active, "validated_vad")

    def test_silence_missing_audio_and_energy_are_unknown(self):
        analyzer = AudioActivityAnalyzer()
        self.assertFalse(analyzer.analyze(1, False, "validated_vad")["speech_like"])
        self.assertIsNone(analyzer.analyze(1, True, "rms_energy")["speech_like"])
        self.assertIsNone(analyzer.analyze(1, None, "unknown")["speech_like"])
        self.assertFalse(self.fusion.decide(2, None, {}, []).available)

    def test_one_face_without_visual_landmark_evidence_abstains(self):
        visual = VisualSpeechMotionAnalyzer().analyze([{"timestamp": 2, "track_id": 7, "box": [0, 0, 90, 90]}])
        decision = self.fusion.decide(2, self.audio(), visual, [7])
        self.assertIsNone(decision.track_id)

    def test_two_face_aligned_evidence_can_produce_only_experimental_candidate(self):
        visual = {t: {11: .9, 12: .1} for t in (1.8, 1.9, 2.0, 2.1)}
        decision = self.fusion.decide(2, self.audio(), visual, [11, 12])
        self.assertEqual(decision.track_id, 11)
        self.assertFalse(decision.diagnostics["score_is_calibrated_probability"])

    def test_ambiguous_offscreen_scene_cut_and_hysteresis_fail_closed(self):
        ambiguous = {t: {1: .6, 2: .58} for t in (1.8, 1.9, 2.0, 2.1)}
        self.assertIsNone(self.fusion.decide(2, self.audio(), ambiguous, [1, 2]).track_id)
        self.assertIsNone(self.fusion.decide(2, self.audio(), {}, []).track_id)
        clear = {t: {1: .1, 2: .95} for t in (1.8, 1.9, 2.0, 2.1)}
        held = self.fusion.decide(2, self.audio(), clear, [1, 2], previous_track_id=1, held_seconds=0)
        self.assertEqual(held.track_id, 1)
        cut = self.fusion.decide(2, self.audio(), clear, [1, 2], scene_cut=True)
        self.assertEqual(cut.track_id, 2)

    def test_invalid_timestamps_and_weak_visual_samples_are_rejected(self):
        self.assertFalse(self.fusion.decide(float("nan"), self.audio(), {}, []).available)
        rows = [{"timestamp": 1, "track_id": 1, "mouth_motion": .8, "landmarks_valid": False, "stable_face": True}]
        self.assertEqual(VisualSpeechMotionAnalyzer().analyze(rows), {})

    def test_benchmark_only_scores_provided_labels_and_abstention(self):
        result = evaluate_predictions([
            {"scene_id": "a", "speaking_track_id": 2, "predicted_track_id": 2},
            {"scene_id": "a", "speaking_track_id": 1, "predicted_track_id": 2},
            {"scene_id": "b", "speaking_track_id": "offscreen", "predicted_track_id": 1},
            {"scene_id": "b", "speaking_track_id": "unknown", "predicted_track_id": None},
        ])
        self.assertEqual(result["accuracy_when_predicted"], .5)
        self.assertEqual(result["coverage"], 1.0)
        self.assertEqual(result["false_offscreen_attributions"], 1)
        self.assertEqual(evaluate_predictions([])["accuracy_status"], "NOT MEASURED")


if __name__ == "__main__":
    unittest.main()
