"""Static demo content per organization: knowledge base files, scorecards, prompt versions and
conversation templates for the synthetic generator. All data is fictional."""
import copy
import json
from pathlib import Path

from app.models import DocType

SAMPLES = Path(__file__).resolve().parents[2] / "sample_data"

KB = {
    "acme-retail": [
        ("refund_policy.md", DocType.REFUND_GUIDELINE, "Acme Retail Refund Policy"),
        ("shipping_and_delivery.md", DocType.POLICY, "Shipping and Delivery Policy"),
        ("goodwill_and_discounts.md", DocType.POLICY, "Goodwill Gestures and Discounts"),
        ("warranty_faq.md", DocType.FAQ, "Warranty FAQ"),
        ("handling_standards.md", DocType.POLICY, "Call and Chat Handling Standards"),
    ],
    "globex-telecom": [
        ("billing_disputes.md", DocType.POLICY, "Billing Disputes Policy"),
        ("roaming.md", DocType.PRODUCT_DOC, "International Roaming"),
        ("plan_changes.md", DocType.PRODUCT_DOC, "Plan Upgrades and Downgrades"),
        ("sim_replacement.md", DocType.POLICY, "SIM and eSIM Replacement"),
        ("network_outage_credits.md", DocType.REFUND_GUIDELINE, "Network Outage Compensation"),
        ("porting_out.md", DocType.POLICY, "Number Porting"),
        ("device_payment_plans.md", DocType.FAQ, "Device Payment Plans"),
        ("handling_standards.md", DocType.POLICY, "Customer Handling Standards"),
    ],
    "initech-bank": [
        ("card_blocking.md", DocType.POLICY, "Lost or Stolen Cards"),
        ("disputes_chargebacks.md", DocType.REFUND_GUIDELINE, "Disputes and Chargebacks"),
        ("fraud.md", DocType.POLICY, "Fraud and Unauthorised Transactions"),
        ("kyc.md", DocType.POLICY, "KYC Requirements"),
        ("fees_and_charges.md", DocType.FAQ, "Fees and Charges"),
        ("account_closure.md", DocType.POLICY, "Account Closure"),
        ("handling_standards.md", DocType.POLICY, "Customer Handling Standards"),
    ],
}


def _scorecard(name: str, company: str, verify_rule: str, compliance_rule: str, threshold: float = 70) -> dict:
    base = json.loads((SAMPLES / "criteria" / "retail_qa.json").read_text())
    spec = copy.deepcopy(base)
    spec["name"], spec["pass_threshold"] = name, threshold
    spec["description"] = f"Standard scorecard for {company} chats, calls and emails."
    for c in spec["criteria"]:
        if c["key"] == "identity_verification":
            c["rule"], c["source"] = verify_rule, f"{company} Handling Standards > Verification"
        elif c["key"] == "policy_compliance":
            c["rule"], c["source"] = compliance_rule, f"{company} policies"
        elif c.get("rule"):
            c["rule"] = c["rule"].replace("Acme Retail", company)
            c["source"] = (c.get("source") or "").replace("Call and Chat Handling Standards",
                                                          f"{company} Handling Standards")
    return spec


def scorecards() -> dict[str, list[dict]]:
    """Five criteria versions in total: Acme v1+v2, Globex v1, Initech v1+v2."""
    acme_v1 = json.loads((SAMPLES / "criteria" / "retail_qa.json").read_text())
    acme_v2 = {**copy.deepcopy(acme_v1), "pass_threshold": 75,
               "change_note": "Raise the pass mark to 75 after Q4 calibration"}
    globex = _scorecard("Telecom Support QA", "Globex Telecom",
                        "Before discussing account details, verify the registered mobile number AND date of birth.",
                        "Goodwill credits above 10% need supervisor approval. Never promise cash refunds for billing "
                        "credits or block a porting request.")
    initech_v1 = _scorecard("Banking Support QA", "Initech Bank",
                            "Before discussing any account, verify the registered phone number AND the last 4 digits "
                            "of the account number. Never ask for PIN, CVV or OTP.",
                            "Only one non-maintenance fee reversal per year without approval. Never promise "
                            "dispute outcomes or interest rate changes.")
    initech_v2 = {**copy.deepcopy(initech_v1), "pass_threshold": 80,
                  "change_note": "Stricter pass mark for regulated banking conversations"}
    return {"acme-retail": [acme_v1, acme_v2], "globex-telecom": [globex],
            "initech-bank": [initech_v1, initech_v2]}


TIMELINE_CHECK = ("\n- When the agent states a timeline, an amount or a percentage, compare the exact number and "
                  "unit with the evidence before choosing a verdict.")

# Templates: (subject, customer message, good agent statement, bad agent statement)
TEMPLATES = {
    "acme-retail": [
        ("Refund status", "I returned my order last week, when will I get my money?",
         "Approved refunds reach your original payment method within 5 to 7 business days, and yours was approved "
         "today.", "Your refund will reach you within 24 hours."),
        ("Damaged item", "The item I received is damaged.",
         "Damaged items qualify for a full refund within 30 days of delivery, so I have raised the refund now.",
         "Damaged items can be refunded within 90 days of delivery, I have raised it."),
        ("Late delivery", "My order is several days late.",
         "Because it arrived more than 3 business days late, I have refunded the shipping fee.",
         "I have refunded the shipping and added a 25% discount voucher for the delay."),
        ("Warranty question", "Is my blender still under warranty after 10 months?",
         "All appliances carry a 12-month manufacturer warranty, so it is covered and I have arranged a pickup.",
         "Appliances carry a 6-month warranty, so it is no longer covered."),
    ],
    "globex-telecom": [
        ("Double charge on bill", "I was charged twice for my roaming pack this month.",
         "I have logged a billing dispute. Billing disputes are resolved within 10 business days, and the disputed "
         "amount is not due while it is open.",
         "I have refunded the double charge to your bank account and it will arrive within 24 hours."),
        ("Roaming for a trip", "I travel to Singapore tomorrow evening. Will my phone work?",
         "Roaming must be activated at least 24 hours before travel, so I have activated it now.",
         "Roaming works automatically everywhere, there is nothing to activate."),
        ("Downgrade plan", "I want a cheaper plan.",
         "Downgrades take effect from the next billing cycle, and there is no fee for changing plans once every "
         "30 days.", "Your downgrade is effective immediately and I have waived the exit fee for your contract."),
        ("Lost SIM", "I lost my SIM card yesterday.",
         "A replacement SIM costs INR 100 and is delivered in 2 to 3 business days, I have placed the order.",
         "I have swapped your number to a new SIM right away, it will work within 1 hour."),
        ("Network outage", "There was no network in my area for two days.",
         "You will receive a credit of one day of plan rental for each full day of outage, so 2 days are credited.",
         "I'll credit 50% of your monthly bill for the outage."),
        ("Porting out", "I want to move my number to another operator.",
         "Porting completes within 3 business days once you request the porting code by SMS.",
         "I cannot release your porting code until you speak to our retention team."),
    ],
    "initech-bank": [
        ("Lost debit card", "I lost my debit card at the mall.",
         "I have blocked your card immediately. A replacement debit card is delivered in 5 to 7 business days.",
         "I have blocked it. A replacement card will reach you within 24 hours at no cost."),
        ("Card transaction dispute", "There is a charge of INR 12,000 I do not recognise.",
         "Disputes above INR 5,000 get a provisional credit within 10 business days, and the chargeback "
         "investigation takes up to 45 days.", "I guarantee the chargeback will be approved within 3 days."),
        ("Fraudulent transaction", "Someone used my card online two days ago.",
         "Because you reported it within 3 days, you have zero liability for this unauthorised transaction.",
         "You will have to pay 50% of the fraudulent amount as per policy."),
        ("Fee reversal", "Why was I charged a fee this month?",
         "I have reversed this fee as a one-time courtesy; further reversals need branch manager approval.",
         "I have reversed all your fees for this year and lowered your interest rate."),
        ("KYC reminder", "I got a message about KYC. What do I need to do?",
         "Re-KYC is due every 2 years and you can complete it online with a video call.",
         "You can ignore it, re-KYC is optional and transfers will not be affected."),
        ("Close account", "I want to close my savings account.",
         "Closure is completed within 7 business days, and there is no closure fee since your account is older "
         "than 12 months.", "Your account will be closed today and I have waived the closure fee."),
    ],
}

COMPANY = {"acme-retail": "Acme Retail", "globex-telecom": "Globex Telecom", "initech-bank": "Initech Bank"}
VERIFY = {
    "acme-retail": ("Could you please confirm your order number and the registered email address?",
                    "Order AC-{n}, {email}"),
    "globex-telecom": ("Could you please verify your registered mobile number and date of birth?",
                       "98{n}, born 12 March 1990"),
    "initech-bank": ("Please verify your registered phone number and the last 4 digits of your account number.",
                     "97{n}, account ending {last4}"),
}
AGENT_NAMES = ["Priya", "Neha", "Arjun"]
CUSTOMERS = ["Aarav Shah", "Diya Patel", "Kabir Mehta", "Isha Reddy", "Rohan Gupta", "Sneha Iyer", "Vihaan Joshi",
             "Ananya Das", "Arjun Nair", "Meera Pillai", "Kunal Bose", "Tara Sinha", "Yash Kulkarni", "Nisha Rao",
             "Omar Siddiqui", "Leela Menon"]
