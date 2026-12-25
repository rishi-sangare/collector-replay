# Application draft (not sent)

To: careers@opendebt.ai (the address on the role page; Norman is named there as the contact)
Subject: Voice AI Engineer at OpenDebt

---

Hi Norman,

I built a Pipecat Flows collections agent with a replay harness that fails CI when a change lets the agent mention the debt before the identity check passes. To check it really does, I opened a PR with a small "skip the DOB once they've said their name" edit. Every unit test passed. The replay gate failed with 13 breaches: 12 calls read out the balance before identity was confirmed, one of them to a caller who'd got the date of birth wrong twice, and a hardship caller was never routed. The revert went green. Repo: https://github.com/rishi-sangare/collector-replay, and the PR: https://github.com/rishi-sangare/collector-replay/pull/1

What it does: 25 synthetic callers ring the agent as real 8 kHz audio, at real-time pace, through Silero VAD and Smart Turn v3. Name, then a DOB checked in code, before anything about the debt. Hardship goes to a transfer node, plan amounts are checked by a function and a plan only counts on keypad 1. Last full run: 0 breaches, 25/25 calls ended the way the caller's script expected, 5/5 hardship callers routed, barge-in stopped the agent in 0.30 s and 0.82 s, and p95 from the caller's last word to hearing the agent was 3.72 s. That's on a 7B model on my laptop, so it's more useful for where the time goes than for how fast it can be.

You asked for something real-time I debugged. The one I learned most from: I'd moved DOB parsing into code so the 7B model wasn't sitting on the critical path, and barge-in quietly broke. A caller talking over the disclosure took 17.4 s to stop the agent. I was dropping the transcript when code took the turn, so Pipecat's user aggregator never closed that turn, and the next time the caller spoke there was no new turn and no interruption. Nothing in the unit tests could see that, only a timed call could. Fix was passing a placeholder through so the turn closes, plus a gate that drops the LLM run it would start. Back to 0.30 s. A couple of smaller ones on the way: Smart Turn called 51 of 121 turn ends incomplete on synthetic voices and waited out its 3 s fallback, and a date parser I reused read "twenty seventh" as the 7th, which failed real customers born late in the month.

To be straight: my production voice work is on Retell and Vapi, not Pipecat. This build is my Pipecat. I've built the grading side for those agents before (retell-call-qa scores calls for dead air and talk-over), and the harness pattern here grew out of collections-qa, an EMI-reminder agent on Twilio Media Streams. The README says what's mocked: STT is an oracle, TTS is the Mac's system voice, there's no SIP leg yet and the transfer is an event.

I'm in Mumbai, so 4+ hours of overlap with Sydney is easy, my working morning is your afternoon. Happy to walk through the latency traces on a call.

Rishi Sangare
github.com/rishi-sangare

---

Notes for Rishi (delete before sending):
- Every number above is from `docs/evidence/full4` or `docs/evidence/demo-red-local` and the PR's CI runs. If you rerun and the numbers change, change them here too.
- The page asks for "a repo, demo, or war story", so the war story paragraph is the part to keep even if you cut others.
- Attach or link the 90 s video once it's recorded (script in docs/DEMO-SCRIPT.md).
