### Table 1. End-to-End TIN Triangulation and Volume Scaling

| Points $N$ | Triangles | Area ($\mathrm{m}^2$) | Elapsed (ms) | Throughput (kpts/s) |
| ---: | ---: | ---: | ---: | ---: |
| 1,024 | 1,922 | 24,025.0 | 0.28 | 3621.6 |
| 5,041 | 9,800 | 44,100.0 | 1.62 | 3117.3 |
| 10,201 | 20,000 | 40,000.0 | 4.61 | 2213.9 |
| 50,176 | 99,458 | 111,890.2 | 17.90 | 2803.5 |
| 100,489 | 199,712 | 99,856.0 | 49.15 | 2044.5 |
| 250,000 | 498,002 | 249,001.0 | 117.63 | 2125.4 |
| 499,849 | 996,872 | 498,436.0 | 284.04 | 1759.8 |

### Table 2. Multi-Thread Parallel Scaling & Deterministic Parity

| Scale | Threads | Vol Time (ms) | Vol Speedup | Total Time (ms) | Max Diff ($\mathrm{m}^3$) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 250k pts | 1 | 79.59 | 1.00x | 144.56 | 0.000000 |
| 250k pts | 2 | 12.14 | 6.56x | 69.40 | 0.000000 |
| 250k pts | 4 | 11.50 | 6.92x | 67.76 | 0.000000 |
| 250k pts | 8 | 10.70 | 7.44x | 62.86 | 0.000000 |
| 500k pts | 1 | 24.96 | 1.00x | 162.31 | 0.000000 |
| 500k pts | 2 | 22.04 | 1.13x | 152.13 | 0.000000 |
| 500k pts | 4 | 20.54 | 1.22x | 145.47 | 0.000000 |
| 500k pts | 8 | 26.14 | 0.95x | 168.21 | 0.000000 |

### Table 3. Method Accuracy vs. High-Density Ground Truth

| Method | Cut ($\mathrm{m}^3$) | Fill ($\mathrm{m}^3$) | Mean Err (%) | Runtime (ms) |
| --- | ---: | ---: | ---: | ---: |
| Exact TIN | 20,047.18 | 25,215.73 | 0.306% | 0.30 |
| Grid 5m | 20,048.02 | 25,216.65 | 0.302% | 0.95 |
| Grid 10m | 19,844.26 | 25,009.69 | 1.217% | 0.21 |
| Grid 20m | 19,074.98 | 24,227.64 | 4.676% | 0.09 |
| Section 10m | 20,112.33 | 25,281.33 | 0.014% | 0.15 |
| Section 20m | 20,046.95 | 25,214.13 | 0.309% | 0.07 |

### Table 4. Grade Optimization Cost Reduction vs. Flat-Balance $H_0$

| Terrain | Flat $H_0$ Cost (CNY) | LS Plane Save (%) | Joint Opt Save (%) | $K=3$ Bench DP Save (%) |
| --- | ---: | ---: | ---: | ---: |
| Gentle 2pct | 525,092 | 86.51% | 86.52% | 40.32% |
| Rolling 6pct | 1,334,892 | 70.79% | 70.80% | 34.84% |
| Steep 45deg 14pct | 3,433,186 | 28.56% | 28.56% | 35.47% |

