# Repeated-token fixture

The [initial run](main.txt) on M produced 1,024 prompt tokens and a length stop at 64 generated tokens. All 64 had one ID. The fixture failed its diversity requirement before F ran. The source at [9865c43](https://github.com/RyoSpiralArchitect/sr_go_transformer/tree/9865c43ed724b0a09bd2da9ff12cb5bf8e85ad0a/validation/performance/m4-llama-gate-reuse/order/residency/attention/confirm/functional) had SHA-256 `4d3e5a1c1dca759f8d9bbce3f46fd99331637ff20690d7fc9ef6ece66b07b077` for shape.go.txt. The M executable digest was `ab28c8244ff764516ccbb010aa6c11889f99507d3083b0f070d111affb37a189`.

The synthetic model repeats one block 28 times. The embedding and head table was scaled by 1/128. Increase that single scale to 1/4 to give the input token a stronger contribution through the residual path. Keep the two displaced views of the table, weights in every block, prompt, routing checks, sampling, diversity criterion and exact comparison unchanged. Measure neither speed nor quality. Run both arms from the beginning with the revised fixture.

The [next attempt](power-stop.txt) stopped during synthetic main generation after a change from AC to battery. No F process ran. The main executable digest was `09e742817fb503d1ec27f2d14c93b182bfb9c04b1ac098cd98d8948831ca4a4c`. Keep its six boundary records for comparison with the new main run.

The AC rule protects the separate elapsed-time experiments. This untimed functional check can also run on battery while the charge is at least 50%, with low power mode off. Keep the 30% memory floor, verification checks and fixture unchanged. Restart from the beginning and record no performance estimates.
