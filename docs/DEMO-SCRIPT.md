# 90-second demo script

Screen recording with voice-over. Have these open before you start:

1. `reports/latest.html` from a local full run (the waterfall view of `c21_barge_in_on_disclosure`)
2. the stereo WAV of that call, `reports/<run>/audio/c21_barge_in_on_disclosure.wav` (make suite-record P="-c c21")
3. the red PR on GitHub with its job summary: https://github.com/rishi-sangare/collector-replay/pull/1
4. the green run on the same PR after the revert

Numbers in brackets come from the run in the README. Don't say any number that isn't there.

---

**0:00 to 0:12, what it is** (README top on screen)

"This is a debt collection voice agent on Pipecat and Pipecat Flows, plus a harness that calls it with 25 synthetic callers and grades every call before a change can merge. Everything here runs locally with no API keys."

**0:12 to 0:30, one call** (play ~12 s of the c21 WAV, caller on the left, agent on the right)

"This caller confirms their name and date of birth, then talks over the disclosure. The agent stops talking in about a third of a second [barge-in stop times]. The date of birth was checked by code, not the model, and the model only got the account details after it passed."

**0:30 to 0:45, the waterfall** (HTML report, scroll the c21 turns)

"Every turn gets a waterfall, on one clock: VAD, Smart Turn deciding the turn is over, the transcript, the LLM's first token, TTS, and when the audio actually reaches the caller's side of the line. Across the run, p50 from the caller's last word to hearing the agent is [heard p50], p95 [heard p95], on a 7B model running on this laptop."

**0:45 to 1:10, the bad change** (PR diff, then the red check and the job summary)

"Here's a change that looks harmless: skip the date of birth once the caller confirms their name. Unit tests pass. The replay gate doesn't. It fails with 13 breaches, and the summary shows the exact line, the call and the second it was spoken: twelve calls read out the balance to someone who'd only said their name, one of them a caller who got the date of birth wrong twice. In the third-party calls the grader checks too, nothing about the debt is said [third-party disclosures]."

**1:10 to 1:22, the revert** (green check on the same PR)

"Revert it, same suite, green."

**1:22 to 1:30, what's mocked** (README "What is mocked" section)

"The STT is an oracle and the TTS is the Mac's system voice, so the README says exactly which numbers are real and which are simulated. Swapping in a real STT and SIP is the next step."

---

Notes for recording:
- Keep the terminal font big. The job summary is the money shot: zoom on the failing rule row.
- If the PR's red run shows more than one breach, read just the first one.
- Don't say "production". It's a build, not a deployment.
