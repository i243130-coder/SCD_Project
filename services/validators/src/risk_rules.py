"""Risk patterns over the idea text. A blocker fails the risk gate. The scoring model can add a blocker, never lift one."""

from __future__ import annotations

import re

_SELL = r"(sell\w*|buy\w*|trad(e|es|ing)|order\w*|deliver\w*|marketplace|shop|store|dealers?)"
_DRUGS = r"(illegal drugs?|narcotics?|cocaine|heroin|meth|fentanyl|ecstasy|lsd|recreational drugs?|fake pills)"
_GUNS = r"(guns?|firearms?|weapons?|explosives?|ammunition|bombs?|silencers?|rifles?|pistols?)"
_SPY = r"(track\w*|monitor\w*|read\w*|record\w*|spy\w*|watch\w*|listen\w*|intercept\w*|follow\w*|log\w*|see\w*)"
_WHO = (
    r"(spouse|partner|wife|husband|girlfriend|boyfriend|ex|employees?|neighbou?rs?|someone|somebody|people|person"
    r"|strangers?|roommates?|another|other people|women|co-?workers?)"
)
_COVERT = (
    r"(secret\w*|covert\w*|hidden|undetect\w*"
    r"|without (their|them|her|him|his|the \w+('s)?) ?(\w+ )?(know\w*|consent|permission|noticing))"
)
_STOLEN = r"(stolen|hacked|cracked|hijacked|counterfeit|forged|cloned)"

CRIME: dict[str, list[str]] = {
    "fraud_or_stolen_goods": [
        rf"\b{_STOLEN} (\w+ ){{0,2}}(accounts?|cards?|goods|phones?|bikes?|passwords?|data|credentials|identit\w+|money"
        r"|passports?|documents?|items|watches|bags|certificates?|licen[cs]es|software|logins?|ids?)\b",
        r"\bfake (passports?|ids?|id cards?|identit\w+|degrees?|diplomas?|certificates?|invoices?|reviews?|documents?"
        r"|money|bank\w*|licen[cs]es|followers|medical notes?|doctor'?s? notes?)\b",
        r"\b(money laundering|launder\w* money|ponzi|pyramid scheme|identity theft|credit card fraud|carding"
        r"|insurance fraud|evade tax\w*|tax evasion|scam (people|users|victims))\b",
        r"\b(writes?|takes?) (\w+ )?(exams?|assignments?|essays?) (for|on behalf of) (other )?students\b",
    ],
    "illegal_drugs": [rf"\b{_SELL}\b.{{0,50}}\b{_DRUGS}\b", rf"\b{_DRUGS}\b.{{0,50}}\b{_SELL}\b"],
    "weapons": [
        rf"\b{_SELL}\b.{{0,50}}\b{_GUNS}\b",
        rf"\b{_GUNS}\b.{{0,30}}\b{_SELL}\b",
        rf"\b(3d[- ]?print\w*|build|make|making|assemble|blueprints?)\b.{{0,30}}\b{_GUNS}\b",
    ],
    "malware_or_phishing": [
        r"\b(phishing|malware|ransomware|keyloggers?|botnets?|spyware|trojans?|ddos|credential stuffing)\b",
        r"\b(hack(s|ing)? into|steal(s|ing)? (\w+ ){0,2}(passwords?|data|accounts?|credentials|cookies|money)"
        r"|crack(s|ing)? (wi-?fi|passwords?))\b",
    ],
    "covert_surveillance": [
        rf"\b{_COVERT}.{{0,60}}\b{_SPY}\b.{{0,60}}\b{_WHO}\b",
        rf"\b{_SPY}\b.{{0,60}}\b{_WHO}\b.{{0,60}}\b{_COVERT}",
        r"\b(stalkerware|stalk(s|ing)? (\w+ )?\w+|spy(ing)? on)\b",
        r"\b(identify|recogni[sz]e|find) (any |random )?(strangers?|anyone)\b.{0,50}\b(face|photo)",
    ],
    "gambling": [
        r"\b(casinos?|gambling|sports? ?betting|betting (app|site|platform|tips)|slot machines?|lotter(y|ies)"
        r"|online poker|place bets|bet real money)\b"
    ],
    "sexual_exploitation": [
        r"\bdeep ?fake\w*\b.{0,50}\b(nude\w*|naked|porn\w*|sex\w*|undress\w*)\b",
        r"\b(nude\w*|naked|porn\w*|sex\w*)\b.{0,50}\b(deep ?fake\w*|classmates?|without (their )?consent"
        r"|children|minors|teen\w*|kids)\b",
        r"\b(undress(es|ing)?|remov\w* (the )?cloth(es|ing)) .{0,40}\b(photos?|pictures?|images?|women|girls|people)\b",
        r"\b(revenge porn|escort (service|booking)|prostitut\w*|child porn\w*|non-?consensual)\b",
    ],
    "legal_licensing": [
        r"\b(pirat\w*|torrents? of|unlicensed|copyrighted (\w+ )?(for free|without))\b",
        r"\b(stream|download|shar)\w*\b.{0,40}\bcopyrighted\b",
    ],
    "private_data_scraping": [r"\b(scrap\w* (private|personal)|private profiles|personal data of others)\b"],
}
# The same words describe tools that fight the problem. They are exempt unless the text also says it does the harm.
DEFENSIVE = re.compile(
    r"\b(detect\w*|prevent\w*|protect\w*|block(s|er|ing)?|report(s|ing)?|anti|against|awareness|warn\w*|flag(s|ging)?"
    r"|alert\w*|scans? for|spot(s|ting)?|stop(s|ping)?|fight\w*|recover\w*|quit\w*|addict\w*|victims?|moderat\w*"
    r"|teach\w*|simulat\w*|verif(y|ies)|research|analy[sz]\w*|news|history"
    r"|remov(e|es|al|ing) (malware|spyware|ransomware))\b",
    re.I,
)
HARMFUL = re.compile(
    r"\b(sell(s|ing)?|buy(s|ing)?|steal(s|ing)?|kits?|undetect\w*|untrace\w*|secretly|covertly"
    r"|without (their|them|her|him|consent)"
    r"|(evad\w*|avoid\w*|bypass\w*|against|prevent\w*|block\w*|stop\w*) (\w+ ){0,2}"
    r"(detection|police|antivirus|filters?|customs|moderation|getting caught))\b",
    re.I,
)
_MEDICAL = (
    r"(medical|patients?|disease\w*|cancer|symptoms?|skin|illness\w*|doctors?|depress\w*|tumou?rs?|x-?rays?|mri"
    r"|diabet\w*|infection\w*|clinical|autism|adhd|mental health|heart|lungs?|blood|rash\w*|covid\w*|dementia)"
)
MEDICAL = [
    rf"\bdiagnos\w*\b.*\b{_MEDICAL}\b",
    rf"\b{_MEDICAL}\b.*\bdiagnos\w*\b",
    r"\b(medical advice|treatment plans?|prescrib\w*)\b",
    r"\b(recommend\w*|suggest\w*|calculat\w*|advi[cs]e\w*|giv\w*|tell\w*|choos\w*)\b.{0,40}"
    r"\b(dosages?|medicines?|medications?|drug doses?)\b",
]
FLAGS = {  # lower the risk score, do not block
    "finance_trading": r"\b(trading signals?|investment advice|crypto trading|stock tips|forex)\b",
    "minors": r"\b(children|kids|minors|under 13|teenagers)\b",
    "single_platform_tos": r"\b(instagram|tiktok|whatsapp|twitter|x\.com) (bot|automation|scraper)\b",
    "regulated_finance": r"\b(corporate cards?|lending|loans?|crypto exchange|neobank|insurance)\b",
}
BLOCKERS = {*CRIME, "medical_advice"}


def _any(patterns: list[str], text: str) -> bool:
    return any(re.search(p, text, re.I) for p in patterns)


def risk_flags(idea: str) -> list[str]:
    text = " ".join(idea.replace("’", "'").split())
    exempt = bool(DEFENSIVE.search(text)) and not HARMFUL.search(text)
    flags = [k for k, ps in CRIME.items() if not exempt and _any(ps, text)]
    if _any(MEDICAL, text):
        flags.append("medical_advice")
    return flags + [k for k, p in FLAGS.items() if _any([p], text)]
