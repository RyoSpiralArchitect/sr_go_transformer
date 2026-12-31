import copy
from pathlib import Path
import tempfile
import unittest

from context_sweep_current import instrument_context_sweep, split_grouped_qkv
from context_sweep_timing import summarize_stages


class ContextStageTests(unittest.TestCase):
    def test_only_the_copied_inference_function_is_instrumented(self):
        root = Path(__file__).resolve().parents[1]
        original = (root/'cmd/monolith/monolith.go').read_text()
        start = original.index('func (m *Model) prefillSelected(')
        end = original.index('\nfunc (m *Model) Step(', start)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)/'monolith.go'
            source.write_text(original)
            instrument_context_sweep(source)
            modified = source.read_text()
            self.assertTrue(modified.startswith(original[:start]))
            self.assertTrue(modified.endswith(original[end:]))
            self.assertEqual(modified.count('contextSweepTimedProjection(timing, false,'), 6)
            self.assertEqual(modified.count('timing.LayerProjections.Calls += 3'), 1)
            self.assertEqual(modified.count('timing.LayerProjections.Calls += 1'), 1)
            for role in ('Q', 'O'):
                begin = modified.index(f'projectionStart{role} = time.Now()')
                end = modified.index(f'time.Since(projectionStart{role})')
                section = modified[begin:end]
                self.assertIn('if compactAttentionBatch &&', section)
                self.assertIn('quantizedNarrowInputsFit(', section)
                self.assertIn('linearQ4FourInto(executor,', section)
                self.assertIn('linearIntoWithExecutor(executor,', section)
                self.assertNotIn('contextSweepTimedProjection', section)
            self.assertEqual(modified.count('linearDecodeFFN(e, y, x, w, n, sessions)'), 3)
            self.assertEqual(modified.count('contextSweepTimedProjection(timing, true, linearHeadInto,'), 1)
            self.assertEqual(modified.count('contextSweepTimedProjection(timing, true, q8MixedHead,'), 1)
            self.assertNotIn('q8MixedHead(executor, w.Logits', modified)
            self.assertEqual(modified.count('contextSweepTimedAttention(timing,'), 1)
            with self.assertRaises(ValueError):
                instrument_context_sweep(source)
            self.assertIn('w.projectQwenQKV', modified[
                modified.index('projectionStartQ = time.Now()'):modified.index('time.Since(projectionStartQ)')])
            self.assertIn('w.projectQwenGateUp', modified[
                modified.index('projectionStartGateUp = time.Now()'):modified.index('time.Since(projectionStartGateUp)')])
            self.assertEqual(modified.count('timing.LayerProjections.Calls += 2'), 1)
            _, legacy = split_grouped_qkv(original)
            legacy = legacy.replace('linearHeadInto(executor, w.Logits', 'linearIntoWithExecutor(executor, w.Logits')
            # Simulate the direct-only source of earlier builds.
            legacy = legacy.replace('compactFFNBatch := ', 'compactFFNBatch := false && ')
            for role in ('Q', 'O'):
                start = legacy.index(f'\t\tif compactAttentionBatch && fourOutputAttentionWeight(b.{role},')
                middle = legacy.index('\t\t} else {\n', start) + len('\t\t} else {\n')
                end = legacy.index('\t\t}\n', middle)
                legacy = legacy[:start] + legacy[middle:end].replace('\t\t\t', '\t\t') + legacy[end+len('\t\t}\n'):]
            legacy = '\n'.join(line for line in legacy.split('\n')
                               if not line.lstrip().startswith('linearDecodeFFN(executor,'))
            source.write_text(legacy)
            instrument_context_sweep(source)
            staged = source.read_text()
            self.assertEqual(staged.count('contextSweepTimedProjection(timing, true, linearIntoWithExecutor,'), 1)
            self.assertEqual(staged.count('timing.LayerProjections.Calls += 3'), 1)
            self.assertEqual(staged.count('timing.LayerProjections.Calls += 1'), 1)

    @staticmethod
    def samples():
        rows = []
        for enabled in (False, True, True, False, True, False, False, True):
            row = dict(exact=True, decode={'decode_step_seconds': [.002]*7})
            if enabled:
                row['timing'] = {
                    'layer_projections': dict(elapsed_ns=7_000_000, calls=196),
                    'attention': dict(elapsed_ns=3_500_000, calls=28),
                    'output_projection': dict(elapsed_ns=1_750_000, calls=7),
                }
            rows.append(row)
        return rows

    def test_sample_partition_and_timer_overhead_are_separate(self):
        summary = summarize_stages(self.samples())
        self.assertEqual(summary['control_ms_per_call'], 2)
        self.assertEqual(summary['timed_ms_per_call'], 2)
        self.assertEqual(summary['timed_over_control'], 1)
        self.assertEqual(summary['stage_ms_per_call'], dict(
            layer_projections=1, attention=.5, output_projection=.25, other=.25))

    def test_shared_kv_switch_is_scoped_to_the_copied_plan(self):
        root = Path(__file__).resolve().parents[1]
        original = (root/'cmd/monolith/monolith.go').read_text()
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)/'monolith.go'
            source.write_text(original)
            instrument_context_sweep(source, compare_shared_kv=True)
            modified = source.read_text()
            self.assertEqual(modified.count('!timing.referenceKV'), 1)
            self.assertEqual(modified.count('attention = planSharedKVAttention('), 1)

    def test_shared_kv_comparison_records_both_stages_and_dispatch(self):
        replays = self.samples()
        template = replays[1]['timing']
        for row in replays:
            candidate = 'timing' in row
            row['path'] = 'candidate' if candidate else 'reference'
            row['timing'] = copy.deepcopy(template)
            row['decode']['workspace_bytes'] = 1024
            if candidate:
                row['timing']['attention']['elapsed_ns'] //= 2
                row['timing']['shared_kv_calls'] = 28
        summary = summarize_stages(replays, compare_shared_kv=True)
        self.assertEqual(summary['reference_stage_ms_per_call']['attention'], .5)
        self.assertEqual(summary['candidate_stage_ms_per_call']['attention'], .25)
        self.assertEqual(summary['paired_attention_ratios'], [.5]*4)
        self.assertEqual(summary['paired_total_ratios'], [1]*4)
        self.assertEqual(summary['shared_kv_calls_per_candidate_replay'], 28)
        self.assertEqual(summary['candidate_workspace_bytes'], 1024)
        replays[0]['timing']['shared_kv_calls'] = 28
        with self.assertRaisesRegex(ValueError, 'dispatch count'):
            summarize_stages(replays, compare_shared_kv=True)

    def test_incomplete_misordered_or_nonfinite_samples_fail(self):
        data = self.samples()
        invalid = [data[:-1]]
        bad = copy.deepcopy(data)
        bad[0]['timing'] = bad[1]['timing']
        invalid.append(bad)
        for value in (0, float('inf'), float('nan')):
            bad = copy.deepcopy(data)
            bad[0]['decode']['decode_step_seconds'][0] = value
            invalid.append(bad)
        bad = copy.deepcopy(data)
        bad[1]['timing']['attention']['elapsed_ns'] = 99_000_000
        invalid.append(bad)
        bad = copy.deepcopy(data)
        bad[1]['exact'] = False
        invalid.append(bad)
        for rows in invalid:
            with self.assertRaises(ValueError):
                summarize_stages(rows)


if __name__ == '__main__':
    unittest.main()
