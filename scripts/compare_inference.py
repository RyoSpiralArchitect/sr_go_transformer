#!/usr/bin/env python3
# Copyright 2026 RyoSpiralArchitect
# SPDX-License-Identifier: Apache-2.0
"""Compare two monolith runtime sources with an identical bounded offline probe.

Builds the selected Git baseline and working source into separate Go test
executables. Runs only one resident model at a time in AB/BA order. Source
files must remain immutable until the receipt is complete. No downloads.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import subprocess

from quant_quality import run_measured, runtime_names, sha, source_path, stage_runtime


def fp32_probe_tests(root):
    """Share only the FP32 benchmarks and their portable fixture dependencies.

    Copying every test from the newer tree can give the baseline references
    to platform kernels or scheduler APIs that exist only in the candidate.
    """
    fixtures = ('generate_workers', 'hf_inference', 'hf_loader', 'hf_serving',
                'hf_tokenizer', 'inference_workers', 'inference_workspace',
                'linear_backward', 'monolith', 'prefill', 'prompt_prefill',
                'q4', 'q8', 'serving_lifecycle', 'streaming')
    return [root / 'cmd/monolith' / (name + '_test.go') for name in fixtures]


def isolated_go_environment(*, q4_ffn_neon=False, q4_ffn_avx2=False, q8_head_avx2=False):
    # An empty GOFLAGS still falls back to the user go.env file. Disable that
    # file as well as process flags, workspaces and automatic downloads.
    env = dict(os.environ, HF_HUB_OFFLINE='1', GOMAXPROCS='4', CGO_ENABLED='0',
               GOENV='off', GOWORK='off', GOFLAGS='', GOEXPERIMENT='',
               GOTOOLCHAIN='local', GOPROXY='off', GOSUMDB='off')
    for key in ('HF_TOKEN', 'GOGC', 'GOMEMLIMIT', 'GODEBUG', 'MONOLITH_Q4_FFN_NEON',
                'MONOLITH_Q4_FFN_AVX2', 'MONOLITH_Q8_HEAD_AVX2'):
        env.pop(key, None)
    if q4_ffn_neon:
        env['MONOLITH_Q4_FFN_NEON'] = '1'
    if q4_ffn_avx2:
        env["MONOLITH_Q4_FFN_AVX2"] = "1"
    if q8_head_avx2:
        env["MONOLITH_Q8_HEAD_AVX2"] = "pair"
    return env


def numerical_signature(report):
    """Keep inputs and numerical outputs; retain timing/workspace only in reports."""
    return dict(plan=report['plan'], threads=report['threads'],
                kernel_workers=report['kernel_workers'], context=report['context'],
                prefill_tokens_per_session=report['prefill_tokens_per_session'],
                decode_steps=report['decode_steps'], generated_ids_per_session=report['generated_ids_per_session'],
                cases=[dict(sessions=c['sessions'], prompt_ids=c['prompt_ids'],
                            trials=[{k: t[k] for k in ('logits_sha256', 'kv_sha256', 'token_ids')}
                                    for t in c['trials']]) for c in sorted(report['cases'], key=lambda c: c['sessions'])])


def process_schedule(case_order):
    """Cross both process order and case position without changing the workload."""
    if case_order not in ('fixed', 'balanced'):
        raise ValueError('Unknown case-order protocol')
    return [(variant, [2, 1] if case_order == 'balanced' and index >= 2 else [1, 2])
            for index, variant in enumerate(('before', 'after', 'after', 'before'))]


def validate_case_order(report, expected):
    if report.get('case_order') != expected or [c['sessions'] for c in report['cases']] != expected:
        raise RuntimeError('Probe did not execute the requested case order')


def write_parity_receipt(path, receipt, matched):
    # A valid disagreement is a completed result. Keep the entire bounded
    # schedule and verified build/model identities before signaling failure.
    with path.open('x') as out:
        json.dump(receipt, out, indent=2, ensure_ascii=False, allow_nan=False)
        out.write('\n')
    if not matched:
        raise RuntimeError(f'Numerical disagreement; comparison retained in {path}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', type=Path, required=True)
    parser.add_argument('--id', required=True, help='Pinned model catalog ID')
    parser.add_argument('--baseline-ref', required=True, help='Local Git commit to compare')
    parser.add_argument('--weight-format', choices=('q8', 'q4-mixed'), default='q4-mixed')
    parser.add_argument("--q4-ffn-avx2", action="store_true", help="enable the optional Linux amd64 Q4 FFN kernel")
    parser.add_argument("--q8-head-avx2", action="store_true",
                        help="request the paired Linux amd64 Q8 head in both variants where supported")
    parser.add_argument('--q4-ffn-neon', action='store_true',
                        help='opt in to the Darwin arm64 Q4 FFN kernel in runtimes that support it')
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--case-order', choices=('fixed', 'balanced'), default='fixed',
                        help='fixed preserves 1,2; balanced reverses cases in the second process pair')
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    model, output = args.model.resolve(), args.output_dir.resolve()
    baseline = subprocess.check_output(['git', 'rev-parse', '--verify', '--end-of-options',
                                        args.baseline_ref+'^{commit}'], cwd=root, text=True).strip()
    catalog_path = root/'validation/hf/model-profiles.json'
    source = next(x for x in json.loads(catalog_path.read_text())['models'] if x['id'] == args.id)
    for name, expected in source['files'].items():
        if sha(model/name) != expected:
            raise RuntimeError('Pinned source mismatch: '+name)
    output.mkdir(parents=True, exist_ok=False)
    inputs = [*(source_path(root, n) for n in runtime_names(root)), root/'go.mod', root/'go.sum', source_path(root, 'inference_perf_test.go'),
              root/'validation/quality/corpus.json', catalog_path,
              Path(__file__), root/'scripts/quant_quality.py', root/'scripts/go.sh']
    source_hashes = {str(p.relative_to(root)): sha(p) for p in inputs}
    env = isolated_go_environment(q4_ffn_neon=args.q4_ffn_neon, q4_ffn_avx2=args.q4_ffn_avx2,
                                  q8_head_avx2=args.q8_head_avx2)
    env.update(MONOLITH_PERF_MODEL=str(model), MONOLITH_PERF_CORPUS=str(root/'validation/quality/corpus.json'),
               MONOLITH_PERF_FORMAT=args.weight_format)
    # scripts/go.sh intentionally changes to the repository root. Resolve its
    # toolchain once, then invoke Go directly in each isolated build directory.
    goroot = subprocess.check_output([str(root/'scripts/go.sh'), 'env', 'GOROOT'],
                                     cwd=root, env=env, text=True).strip()
    go = str(Path(goroot)/'bin/go')
    effective = json.loads(subprocess.check_output([go, 'env', '-json', 'GOENV', 'GOFLAGS',
        'GOWORK', 'GOTOOLCHAIN', 'GOEXPERIMENT', 'GOPROXY', 'GOSUMDB', 'GOOS', 'GOARCH'],
        cwd=root, env=env, text=True))
    # `go env GOENV` prints an empty path when GOENV=off disables the file.
    expected = dict(env, GOENV='')
    if any(effective[key] != expected[key] for key in effective if key not in ('GOOS', 'GOARCH')):
        raise RuntimeError('Effective Go build configuration differs from the protocol')
    builds = {}
    for variant in ('before', 'after'):
        build = output/variant
        build.mkdir()
        names = stage_runtime(root, build, baseline if variant == 'before' else None)
        # The harness is identical for both runtimes and compiles by itself.
        (build/'inference_perf_test.go').write_bytes(source_path(root, 'inference_perf_test.go').read_bytes())
        binary = build/'probe.test'
        with (build/'build.log').open('w') as log:
            subprocess.run([go, 'test', '-c', '-trimpath', '-o', str(binary), '.'],
                           cwd=build, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=300, check=True)
        builds[variant] = dict(binary_sha256=sha(binary),
                               inputs_sha256={n: sha(build/n) for n in [*names, 'inference_perf_test.go']})
    # Two process pairs reverse run order. Each process warms both cases, then
    # measures three trials per case. Loading is outside the forward intervals.
    signature, reports, matched = None, [], True
    schedule = process_schedule(args.case_order)
    for index, (variant, case_order) in enumerate(schedule):
        build = output/variant
        result = output/(str(index)+'-'+variant+'.json')
        env['MONOLITH_PERF_OUTPUT'] = str(result)
        env['MONOLITH_PERF_CASE_ORDER'] = ','.join(map(str, case_order))
        with (output/(str(index)+'-'+variant+'.log')).open('w') as log:
            resources = run_measured([str(build/'probe.test'), '-test.run=^TestHFInferencePerformance$',
                                      '-test.v', '-test.timeout=11m'], cwd=root, env=env,
                                     stdout=log, stderr=subprocess.STDOUT, timeout=700)
        report = json.loads(result.read_text())
        if report['plan']['weight_format'] != args.weight_format:
            raise RuntimeError('Probe loaded an unexpected weight format')
        validate_case_order(report, case_order)
        current = numerical_signature(report)
        if signature is None:
            signature = current
        same = signature == current
        matched = matched and same
        reports.append(dict(variant=variant, process_index=index, report=report, process_resources=resources))
        print(index, variant, 'complete; signature ' + ('matches' if same else 'differs'), flush=True)
    if source_hashes != {str(p.relative_to(root)): sha(p) for p in inputs}:
        raise RuntimeError('Source or protocol changed during comparison')
    for name, expected in source['files'].items():
        if sha(model/name) != expected:
            raise RuntimeError('Pinned model changed during comparison: '+name)
    for variant, manifest in builds.items():
        if sha(output/variant/'probe.test') != manifest['binary_sha256']:
            raise RuntimeError('Probe executable changed')
        if {n: sha(output/variant/n) for n in manifest['inputs_sha256']} != manifest['inputs_sha256']:
            raise RuntimeError('Build inputs changed')
    receipt = dict(format='monolith-runtime-comparison-v2', baseline_commit=baseline,
                   case_order_protocol=args.case_order, process_schedule=schedule, weight_format=args.weight_format,
                   model=source['repo'], revision=source['revision'], files=source['files'],
                   host=platform.system()+'/'+platform.machine(),
                   go_version=subprocess.check_output([go, 'version'], cwd=root, env=env, text=True).strip(),
                   hf_hub_offline=True, builds=builds, source_inputs_sha256=source_hashes,
                   numerical_identity=matched, reports=reports, effective_go_env=effective,
                   environment={k: env.get(k) for k in ('GOMAXPROCS', 'CGO_ENABLED', 'GOENV', 'GOWORK',
                       'GOFLAGS', 'GOEXPERIMENT', 'GOTOOLCHAIN', 'GOPROXY', 'GOSUMDB', 'GOGC', 'GOMEMLIMIT',
                       'GODEBUG', 'MONOLITH_Q4_FFN_NEON', 'MONOLITH_Q4_FFN_AVX2', 'MONOLITH_Q8_HEAD_AVX2')},
                   note='One resident model per process; fixed 8-token prefixes, 7 decode calls, 1/2 sessions. Core forward timing only; peak RSS spans each full process. Not HTTP throughput or a language-quality benchmark.')
    write_parity_receipt(output/'receipt.json', receipt, matched)


if __name__ == '__main__':
    main()
