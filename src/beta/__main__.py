"""python -m src.beta: the two plans, printed, with nothing placed and nothing played."""
import json

from src.beta import handoff, hold


def main():
    print(json.dumps({
        "hold": {
            "tool_call": hold.decide("tool", seconds=3),
            "announced_hold": hold.decide("hold", seconds=20, said_it=True),
            "unannounced_hold": hold.decide("hold", seconds=20),
            "tool_that_ran_long": hold.decide("tool", seconds=30),
            "transfer_dialling": hold.decide("transfer"),
        },
        "handoff": {
            "person_first_8s": handoff.person_first(8, other_voicemail_s=25),
            "person_first_past_voicemail": handoff.person_first(20, other_voicemail_s=18),
            "transfer": handoff.handoff("+15551234567", brief="dentist, booking", joined=True),
            "conference": handoff.handoff("+15551234567", stay=True, joined=True),
            "nobody_joined": handoff.handoff("+15551234567", joined=False),
        },
    }, indent=1))


if __name__ == "__main__":
    main()
