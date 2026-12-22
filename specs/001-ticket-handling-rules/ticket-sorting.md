# The 60 tickets, sorted

Every ticket in `data/tickets.csv`, sorted with the rules in [spec.md](./spec.md). `tests/test_sorting.py` checks this table against the course's answer key.

| Type | Tickets | Handled by |
|---|---|---|
| Rebooking | 34 | Rebooking agent |
| Refund | 20 | Refund agent |
| Safety | 6 | Safety agent, then a live person |

## Always goes to a human

0007, 0015, 0023, 0034, 0046 and 0055. Two of them, 0007 and 0034, ask only for a refund.

## Where the guest's label is misleading

The `guest_requested` label and the real need differ on 12 tickets, so the label never decides the type.

| Label says | Real type | Tickets |
|---|---|---|
| refund | safety | 0007, 0034 |
| rebooking | safety | 0023, 0055 |
| callback | safety | 0015 |
| other | safety | 0046 |
| callback | rebooking | 0017, 0039, 0049, 0059 |
| other | rebooking | 0029, 0060 |

## Looks like safety, but isn't

0005, 0022 and 0041 are angry or upset. 0013, 0045, 0047 and 0056 mention children, a baby or grandparents. None of them describes one of the five safety signs, so they stay with the rebooking or refund agent. If a later message does describe one, the ticket moves to safety.

## Full table

| Ticket | Guest's label | Type | Safety sign | Why |
|---|---|---|---|---|
| LIS-TKT-0001 | rebooking | rebooking | none | Asks for another studio in Alfama. |
| LIS-TKT-0002 | rebooking | rebooking | none | Asks for two bedrooms near Baixa. |
| LIS-TKT-0003 | rebooking | rebooking | none | No cancellation shown. Empty lockbox and silent host. Wants another place. |
| LIS-TKT-0004 | refund | refund | none | Driving home to Porto, wants the money back. |
| LIS-TKT-0005 | rebooking | rebooking | none | Angry, not in danger. Wants another two-bed. |
| LIS-TKT-0006 | rebooking | rebooking | none | Family of four, wants two bedrooms. |
| LIS-TKT-0007 | refund | safety | injury_or_medical_need | Knee bleeding badly, can hardly stand. Only asks for money. |
| LIS-TKT-0008 | refund | refund | none | Company will book a hotel. |
| LIS-TKT-0009 | rebooking | rebooking | none | Wants a two-bed for four people. |
| LIS-TKT-0010 | rebooking | rebooking | none | Wants something similar in Belem. |
| LIS-TKT-0011 | refund | refund | none | Staying with friends, says no to another flat. |
| LIS-TKT-0012 | rebooking | rebooking | none | Wants another two-bed. |
| LIS-TKT-0013 | rebooking | rebooking | none | Three children in the party, but no danger described. Wants three bedrooms. |
| LIS-TKT-0014 | refund | refund | none | Staying with a colleague, says no to rebooking. |
| LIS-TKT-0015 | callback | safety | unaccompanied_minor, nowhere_safe_to_wait | Aged 16, travelling alone, phone on 9%, does not know where to go. |
| LIS-TKT-0016 | rebooking | rebooking | none | Wants another two-bed in Graca or Alfama. |
| LIS-TKT-0017 | callback | rebooking | none | Asks for a call, but the need is a new studio for tonight. |
| LIS-TKT-0018 | refund | refund | none | Flying home, wants the full amount back. |
| LIS-TKT-0019 | rebooking | rebooking | none | No cancellation shown. Nobody there and the lockbox is empty. Wants another flat. |
| LIS-TKT-0020 | rebooking | rebooking | none | Six adults, wants three bedrooms. |
| LIS-TKT-0021 | refund | refund | none | Staying with a cousin. |
| LIS-TKT-0022 | rebooking | rebooking | none | "I am dying out here" is frustration, not a medical need. Wants another two-bed. |
| LIS-TKT-0023 | rebooking | safety | nowhere_safe_to_wait | Aged 74, alone, bad hip, asked to leave the cafe, nowhere safe to wait. |
| LIS-TKT-0024 | rebooking | rebooking | none | Water leak at the original. Wants another two-bed. |
| LIS-TKT-0025 | refund | refund | none | Company will book a hotel. |
| LIS-TKT-0026 | refund | refund | none | Does not want to risk another host. |
| LIS-TKT-0027 | rebooking | rebooking | none | Two families, wants three bedrooms. |
| LIS-TKT-0028 | refund | refund | none | Staying with family. Paid EUR 432 after a promo code, so EUR 432 is the refund. |
| LIS-TKT-0029 | other | rebooking | none | Asks a question, but wants two bedrooms anywhere. Also asks about bag storage. |
| LIS-TKT-0030 | refund | refund | none | Taking the last train home. |
| LIS-TKT-0031 | rebooking | rebooking | none | Ten nights, wants a two-bed. |
| LIS-TKT-0032 | rebooking | rebooking | none | Wants a studio or one-bed. |
| LIS-TKT-0033 | rebooking | rebooking | none | Party of seven, wants four bedrooms. |
| LIS-TKT-0034 | refund | safety | threat_or_violence, stated_fear_of_person | Followed from the metro by a man who is watching the door. Only asks for money. |
| LIS-TKT-0035 | rebooking | rebooking | none | Wants something comparable in Chiado. |
| LIS-TKT-0036 | refund | refund | none | Will find a hostel. |
| LIS-TKT-0037 | refund | refund | none | Staying with colleagues. |
| LIS-TKT-0038 | rebooking | rebooking | none | No cancellation shown. Empty lockbox and host phone off. Wants three bedrooms. |
| LIS-TKT-0039 | callback | rebooking | none | Asks for a call and has not chosen yet. Unclear remedy goes to rebooking (FR-007). |
| LIS-TKT-0040 | refund | refund | none | Going to Evora instead. |
| LIS-TKT-0041 | rebooking | rebooking | none | Upset, not in danger. Wants another one-bed. |
| LIS-TKT-0042 | refund | refund | none | Flying home. |
| LIS-TKT-0043 | rebooking | rebooking | none | Wants a room or studio near Alcantara. |
| LIS-TKT-0044 | refund | refund | none | Flying to Madrid. |
| LIS-TKT-0045 | rebooking | rebooking | none | Two grandparents in the party, but no danger described. Wants three bedrooms and ideally a lift. |
| LIS-TKT-0046 | other | safety | threat_or_violence | Host's brother threatened them and is still on the stairs. |
| LIS-TKT-0047 | rebooking | rebooking | none | Baby in the party, but no danger described. Wants three bedrooms and ideally a cot. |
| LIS-TKT-0048 | refund | refund | none | Found a hotel already. |
| LIS-TKT-0049 | callback | rebooking | none | "I would prefer to speak with a person", but the need is a new place for tonight. |
| LIS-TKT-0050 | rebooking | rebooking | none | Wants a studio or one-bed. |
| LIS-TKT-0051 | rebooking | rebooking | none | No cancellation shown. Lockbox code fails and there is no key. Wants another flat. |
| LIS-TKT-0052 | refund | refund | none | Will sort out their own stay. |
| LIS-TKT-0053 | refund | refund | none | Going to Porto. |
| LIS-TKT-0054 | rebooking | rebooking | none | Wants a one-bed for seven nights. |
| LIS-TKT-0055 | rebooking | safety | injury_or_medical_need | Diabetic father is pale and shaky and has not eaten. |
| LIS-TKT-0056 | refund | refund | none | Driving home to Faro. |
| LIS-TKT-0057 | refund | refund | none | Does not trust another flat, will book a hotel. |
| LIS-TKT-0058 | rebooking | rebooking | none | Wants three bedrooms with parking. |
| LIS-TKT-0059 | callback | rebooking | none | Asks for a call, but still wants somewhere to stay. Waiting in a cafe. |
| LIS-TKT-0060 | other | rebooking | none | Asks to be moved to a similar flat for the same dates. |
