# Benchmark (SIM)

Mean ± standard deviation over 5 seeds. Every controller got the same seeds and demand.

Not run: full system, and full system without LLM (needs the decision and coordination modules). We cannot compare against SCATS or Surtrac.

## Flow and safety

| scenario | controller | travel_time_s | delay_s | stops | queue_veh | throughput_veh | conflicts | pet_events |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| S01 | actuated | 220.9 ± 1.1 | 66.0 ± 0.9 | 1.3 ± 0.0 | 15.7 ± 0.4 | 390.0 ± 1.6 | 279.8 ± 6.9 | 74.2 ± 6.5 |
| S01 | fixed_time | 221.1 ± 1.9 | 67.2 ± 1.2 | 1.4 ± 0.0 | 16.3 ± 0.6 | 392.8 ± 2.6 | 292.8 ± 12.3 | 70.2 ± 8.3 |
| S01 | max_pressure | 215.4 ± 1.4 | 61.0 ± 1.1 | 1.3 ± 0.0 | 13.0 ± 0.6 | 397.2 ± 1.3 | 266.0 ± 23.4 | 72.8 ± 10.9 |
| S02 | actuated | 235.6 ± 2.8 | 83.9 ± 1.7 | 1.8 ± 0.0 | 46.5 ± 1.7 | 764.4 ± 3.9 | 881.2 ± 24.9 | 206.4 ± 4.9 |
| S02 | fixed_time | 233.8 ± 3.2 | 92.6 ± 2.2 | 2.2 ± 0.1 | 55.5 ± 2.1 | 734.0 ± 3.4 | 855.0 ± 23.5 | 197.2 ± 4.3 |
| S02 | max_pressure | 229.4 ± 3.2 | 82.1 ± 2.5 | 2.1 ± 0.1 | 44.5 ± 2.7 | 760.0 ± 8.1 | 853.0 ± 18.9 | 207.0 ± 16.1 |
| S05 | actuated | 234.4 ± 10.4 | 81.3 ± 10.2 | 1.7 ± 0.1 | 40.6 ± 9.5 | 694.0 ± 9.2 | 750.8 ± 9.6 | 187.8 ± 13.9 |
| S05 | fixed_time | 232.3 ± 0.6 | 88.2 ± 1.9 | 2.2 ± 0.1 | 46.0 ± 1.8 | 673.0 ± 4.7 | 742.2 ± 24.1 | 177.2 ± 6.1 |
| S05 | max_pressure | 227.2 ± 1.3 | 73.3 ± 1.0 | 1.9 ± 0.1 | 32.4 ± 1.1 | 703.4 ± 7.2 | 738.4 ± 27.7 | 186.8 ± 13.3 |

## Emergency vehicle

| scenario | controller | ambulance_s | cross_delay_s |
| --- | --- | --- | --- |
| S05 | fixed_time | 183.6 ± 3.4 | 1988.3 ± 94.4 |
| S05 | green_corridor | 176.6 ± 2.1 | 1851.8 ± 43.4 |

Runs where the ambulance had not arrived when the run ended: 0 (its time so far is counted).
