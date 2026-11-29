# DECISIONS.md

## 1. The core boundary / constraint decision

I split the work so that plain code makes every decision and the LLM only writes sentences. The code looks at each account's deposits and flags it only when all of these are true: the deposits are money coming in, each one is below 50,000, they all fall within 72 hours of each other, there are at least 3 of them, and together they add up to more than 50,000. The code also keeps the exact list of deposits that triggered the flag.

The LLM is only given a short summary of a flag that already exists: the account, the rule, how many deposits, the total, and the start and end times. It never sees the raw transactions, and it can't add, remove or change a flag. If what it writes contains a number that wasn't in the summary, or sounds like an accusation, I throw it away and use a fixed template sentence instead.

## 2. What you considered and rejected

The approach I went with 

Filter. Keep only deposits (money coming in) that are below 50,000. Anything at or above 50,000, and all money going out, is dropped.
Group by account. Look at each account on its own, so deposits from different people are never mixed.
Sort by time. Put each account's deposits in time order.
Slide a window. Use two markers, a left and a right, moving forward along the deposits. The right marker adds the next deposit. If the first and last deposit in the window are more than 72 hours apart, the left marker drops the oldest one. (last deposit time − first deposit time > 72) hours
Check and flag. For each window, flag the account if it has at least 3 deposits and the total is more than 50,000. Keep the exact deposits as evidence.

I chose this over comparing every deposit with every other deposit (brute force), because it needs only one pass after sorting, so it stays fast on big data. I still use brute force in a test, to check that both give the same answers.

Rejected: letting the LLM decide or find anything

I did not let the LLM work out any part of the flag. It never decides which deposits count, never checks the 72-hour window, and never adds up the total or chooses who gets flagged.
## 3. Where you used an AI coding agent, and what you did with its output

I gave it the assignment document, config.json, transactions.csv and the DECISIONS template. It:
proposed the deterministic/LLM boundary described in Section 1;
proposed the boundary rules (strict < on each deposit, inclusive 72 hours, strict > on the sum, Decimal for money);
proposed sort by account and time, then a two-pointer window;
I took the ouptut and tried to work on the architectural part and worked on the edge cases part.

## 4. What you're least sure about

The exact 72-hour boundary.

The spec says deposits must fall "within" a 72-hour window but does not say whether a gap of exactly 72 hours is inside or outside. I chose inclusive: the gap between the first and last deposit may be 72h 00m or less, and the code drops the oldest deposit only when the gap is strictly more than 72 hours.
What I verified: the near-miss account ACC-2002 has deposits 72h 01m apart. That is more than 72 hours under either reading, so it is correctly not flagged, and a test on the real data checks it. I also tested the boundary directly: deposits exactly 72h apart are flagged and one minute over is not, and these tests fail if the comparison is changed to >=.

## 5. Time spent and where it went

Approximately 6-7 hours total, 1 hour I gave in problem understanding, 2 hours worked on the solution part, 2 hours worked with coding agents 1 hour on testing of platform.

## 6. Anything you'd do differently with more time

Right now the program loads all the transactions into memory, which is fine for about 500 rows. For much bigger data, I would sort the transactions by account and time on disk and check one account at a time, so only that account's current 72-hour window is in memory. For a live feed, I would give each account to one worker that keeps a running list and total of its recent deposits, and decide what to do when a transaction arrives late.
The LLM step would also need to change. One call per flag is fine for 6 flags, but for thousands I would queue the calls, or use the plain template sentence for the less important flags.

## Data checks

510 transactions across 151 accounts; no empty fields, no duplicate IDs, and the timestamps have no timezone.
Flagged: ACC-1001 to ACC-1006, one episode each.
Near-misses correctly not flagged: ACC-2001 (three deposits of exactly 50,000, not below the threshold) and ACC-2002 (four deposits totalling 54,900, spanning 72h 01m; any 72-hour window holds at most three, totalling 40,900 or less).
ACC-1004 has an 85,000 deposit that is excluded; the account still flags on its other four (52,600 within 24 hours), and the 85,000 deposit is not in the evidence.
Other accounts correctly not flagged: ACC-3011 (3 credits, 24,700), ACC-3012 (2 credits, 55,000, below the minimum count), ACC-3013 (debits), ACC-3010 (credits far apart).
No pair of deposits is exactly 72 hours apart, no qualifying window sums to exactly 50,000, and ACC-2001 is the only account with deposits of exactly 50,000.

## LLM call volume and verification

How many calls. The data produces 6 flags, so the program makes 6 LLM calls, one per flag. I send them one at a time, about 2 seconds apart. That is roughly 28 a minute, just under Groq's free limit of about 30. At this size I don't need batching.

If the limit is hit. I don't keep retrying. If the provider says "too many requests" and the wait is short (30 seconds or less), the program waits once and tries once more. If the wait is longer, or any other error happens, it stops calling the LLM and uses a fixed template sentence for the remaining flags. The flags themselves never change.
