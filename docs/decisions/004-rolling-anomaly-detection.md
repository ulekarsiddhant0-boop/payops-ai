# 004 — Use interpretable rolling windows for anomaly detection

**Decision**  
Compare the latest 24 hours with the preceding seven 24-hour periods. Use the historical median and median absolute deviation with a signal-specific minimum change. Rate checks require enough current payments and multiple populated baseline periods.

**Trade-offs**  
The calculation is reproducible and supports an explanation with observed values, baseline, and threshold. The current time-of-week model is coarse. Scheduled promotions and shifts in merchant traffic can trigger a signal. Sparse activity may delay rate-based detection. An investigation should correlate detections with payment and gateway evidence before proposing a resolution.

**Implementation**  
See [anomalies.py](../../backend/app/anomalies.py) and [finance tests](../../backend/tests/test_finance_core.py).
