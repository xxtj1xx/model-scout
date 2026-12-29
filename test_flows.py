from unittest.mock import patch

import conversation
import pipelines
import test_v4


class GuidedFlowTests(test_v4.Isolated):
    def test_transcription_only_reads_an_explicit_input(self):
        import voice_assistant
        record = dict(kind="transcribe", template="{{input}}")
        other = dict(kind="prompt", template="Make a filename")
        with patch.object(voice_assistant, "transcribe_segments",
                          return_value=dict(truncated=False, transcript="Read")) as speech:
            for steps in ([dict(record, template="/home/someone/call.wav")],
                          [dict(record, template="{{input}}.wav")], [other, record]):
                with self.assertRaisesRegex(ValueError, "direct user input"):
                    pipelines.dispatch(dict(action="save", title="Speech", steps=steps))
            speech.assert_not_called()
            saved = pipelines.dispatch(dict(action="save", title="Speech", steps=[record]))
            row = pipelines.run_pipeline(saved["saved"], "/home/me/selection.wav")
            self.assertEqual(row["final"], "Read")
            self.assertEqual(speech.call_args.args, ("/home/me/selection.wav",))

    def test_input_stays_inert_and_cannot_change_after_preview(self):
        request=dict(action="preview",index=1,input="Literal {{prev}}",previous="Private",
                     steps=[dict(template="{{input}}"),dict(template="Question {{input}}")])
        with patch.object(conversation,"reply",return_value=dict(text="Done",device="CPU",title="Test")) as model:
            preview=pipelines.dispatch(request)
            self.assertEqual(preview["prompt"],"Question Literal {{prev}}")
            self.assertFalse(model.called)
            run=dict(request,action="advance",version=preview["version"])
            with self.assertRaisesRegex(ValueError,"changed"):
                pipelines.dispatch(dict(run,previous="Altered"))
            self.assertFalse(model.called)
            self.assertEqual(pipelines.dispatch(run)["output"],"Done")
            call=model.call_args.args[0]
            self.assertTrue(call["_local_only"])
            self.assertFalse(call["useMemory"])

    def test_skips_without_inference(self):
        request=dict(action="preview",index=0,input="Nothing to change",
                     steps=[dict(contains="approve",template="Write a handoff for {{input}}")])
        preview=pipelines.dispatch(request)
        self.assertTrue(preview["skip"])
        with patch.object(conversation,"reply") as model:
            out=pipelines.dispatch(dict(request,action="advance",version=preview["version"]))
            self.assertEqual(out["output"],request["input"])
            model.assert_not_called()

    def test_oversized_result_is_not_silently_truncated(self):
        with self.assertRaises(ValueError):
            pipelines.dispatch(dict(action="preview",index=0,input="A"*6000,
                                    steps=[dict(template="{{input}} {{input}}")]))
