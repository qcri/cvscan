CVs with a text layer: 19; image-only: 1. Runs per model: 3. Cells are mean ± sample standard deviation over runs.

| Metric | gpt-6.1-sol | claude-opus-5 | gemini-3.1-pro | gemini-3-flash | gemini-3.1-flash-lite |
|---|---|---|---|---|---|
| Name, exact | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 96.5% ± 6.1 |
| Email, exact | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 91.2% ± 3.0 |
| Phone, digits exact | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 96.5% ± 6.1 |
| Education entries, precision | 100.0% ± 0.0 | 100.0% ± 0.0 | 92.9% ± 0.0 | 92.9% ± 0.0 | 83.4% ± 4.0 |
| Education entries, recall | 100.0% ± 0.0 | 100.0% ± 0.0 | 92.9% ± 0.0 | 92.9% ± 0.0 | 77.4% ± 2.1 |
| Education: institution, on paired entries | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 |
| Education: degree level, on paired entries | 100.0% ± 0.0 | 100.0% ± 0.0 | 96.4% ± 0.0 | 96.4% ± 0.0 | 97.4% ± 2.2 |
| Education: start and end years, on paired entries | 100.0% ± 0.0 | 100.0% ± 0.0 | 96.4% ± 0.0 | 96.4% ± 0.0 | 86.0% ± 5.7 |
| Education: in progress / not a degree, on paired entries | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 |
| Experience entries, precision | 98.0% ± 0.0 | 100.0% ± 0.0 | 98.0% ± 0.0 | 100.0% ± 0.0 | 88.5% ± 6.3 |
| Experience entries, recall | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 82.0% ± 7.2 |
| Experience: employer, on paired entries | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 |
| Experience: title, on paired entries | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 97.8% ± 2.3 |
| Experience: start and end dates, on paired entries | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 90.7% ± 4.3 |
| Seniority agrees with reference (judgement) | 96.0% ± 0.0 | 96.7% ± 1.2 | 94.7% ± 2.3 | 94.7% ± 1.2 | 96.5% ± 2.3 |
| Skills, precision | 75.7% ± 3.1 | 99.5% ± 0.9 | 100.0% ± 0.0 | 99.2% ± 0.8 | 100.0% ± 0.0 |
| Skills, recall | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 100.0% ± 0.0 | 96.0% ± 6.9 |
| Years of experience, mean abs. error | 0.01 ± 0.01 | 0.00 ± 0.00 | 0.02 ± 0.00 | 0.00 ± 0.00 | 1.26 ± 0.90 |
| Education score, mean abs. difference | 0.00 ± 0.00 | 0.00 ± 0.00 | 0.00 ± 0.00 | 0.00 ± 0.00 | 1.07 ± 0.20 |
| Experience score, mean abs. difference | 0.10 ± 0.01 | 0.06 ± 0.05 | 0.08 ± 0.05 | 0.36 ± 0.20 | 6.08 ± 4.41 |
| Failed extractions (of CVs × runs) | 0 / 57 | 0 / 57 | 0 / 57 | 0 / 57 | 2 / 57 |
| Latency per attempt, median s | 15.5 | 14.5 | 25.9 | 7.1 | 9.8 |
| Tokens per attempt, mean in / out (attempts counted) | 5,276 / 984 (57) | 6,930 / 1,218 (57) | 4,796 / 2,278 (57) | 4,796 / 1,045 (57) | 5,390 / 1,918 (56) |
| Image-only PDF: completed / name right / roles right | 3/3 runs; 3/3; 6/6 | 3/3 runs; 3/3; 6/6 | 0/3 runs; 0/3; 0/6 | 0/3 runs; 0/3; 0/6 | 0/3 runs; 0/3; 0/6 |
