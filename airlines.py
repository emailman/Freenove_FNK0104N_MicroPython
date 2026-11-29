"""
Airline names by ICAO airline designator: the 3 letters at the start of an airline flight's
callsign (UAL1436 -> UAL -> United). Used by flight_tracker.py's plane details.

Names are kept short enough to fit on one line of flight_tracker's side panel. Add entries as
new ones show up; a callsign that isn't listed (or a private plane, whose callsign is usually
its tail number, e.g. N24211) just falls back to the registration.
"""

AIRLINES = {
    # US mainline
    "AAL": "American Airlines",
    "DAL": "Delta Air Lines",
    "UAL": "United Airlines",
    "SWA": "Southwest Airlines",
    "ASA": "Alaska Airlines",
    "JBU": "JetBlue",
    "NKS": "Spirit Airlines",
    "FFT": "Frontier Airlines",
    "AAY": "Allegiant Air",
    "HAL": "Hawaiian Airlines",
    "SCX": "Sun Country",
    "MXY": "Breeze Airways",
    "VXP": "Avelo Airlines",
    # US regional
    "SKW": "SkyWest",
    "RPA": "Republic Airways",
    "ENY": "Envoy Air",
    "PDT": "Piedmont Airlines",
    "JIA": "PSA Airlines",
    "EDV": "Endeavor Air",
    "ASH": "Mesa Airlines",
    "QXE": "Horizon Air",
    "GJS": "GoJet",
    "AWI": "Air Wisconsin",
    "UCA": "CommuteAir",
    "KAP": "Cape Air",
    "LYM": "Key Lime Air",
    "BTQ": "Boutique Air",
    # Business jets
    "EJA": "NetJets",
    "LXJ": "Flexjet",
    # Cargo
    "FDX": "FedEx",
    "UPS": "UPS Airlines",
    "GTI": "Atlas Air",
    "ABX": "ABX Air",
    "ATN": "Air Transport Intl",
    "CKS": "Kalitta Air",
    "PAC": "Polar Air Cargo",
    "AJT": "Amerijet",
    "AMF": "Ameriflight",
    "CFS": "Empire Airlines",
    "AIP": "Alpine Air Express",
    "MRA": "Martinaire",
    "WGN": "Western Global",
    "NCR": "National Airlines",
    "OAE": "Omni Air",
    "MTN": "Mountain Air Cargo",
    "CLX": "Cargolux",
    "GEC": "Lufthansa Cargo",
    "CJT": "Cargojet",
    # Canada
    "ACA": "Air Canada",
    "JZA": "Jazz",
    "ROU": "Air Canada Rouge",
    "WJA": "WestJet",
    "WEN": "WestJet Encore",
    "TSC": "Air Transat",
    "POE": "Porter Airlines",
    "FLE": "Flair Airlines",
    "SWG": "Sunwing",
    "PCO": "Pacific Coastal",
    # Mexico / Latin America
    "AMX": "Aeromexico",
    "SLI": "Aeromexico Connect",
    "VOI": "Volaris",
    "VIV": "Viva Aerobus",
    "CMP": "Copa Airlines",
    "AVA": "Avianca",
    "LAN": "LATAM",
    # Europe / Middle East
    "BAW": "British Airways",
    "VIR": "Virgin Atlantic",
    "DLH": "Lufthansa",
    "AFR": "Air France",
    "KLM": "KLM",
    "IBE": "Iberia",
    "EIN": "Aer Lingus",
    "ICE": "Icelandair",
    "SAS": "SAS",
    "FIN": "Finnair",
    "SWR": "Swiss",
    "AUA": "Austrian",
    "CFG": "Condor",
    "EDW": "Edelweiss",
    "THY": "Turkish Airlines",
    "UAE": "Emirates",
    "QTR": "Qatar Airways",
    "ETD": "Etihad",
    "SVA": "Saudia",
    "ELY": "El Al",
    "AIC": "Air India",
    # Asia / Pacific
    "JAL": "Japan Airlines",
    "ANA": "All Nippon",
    "TZP": "Zipair",
    "KAL": "Korean Air",
    "AAR": "Asiana",
    "CPA": "Cathay Pacific",
    "EVA": "EVA Air",
    "CAL": "China Airlines",
    "SJX": "Starlux",
    "CCA": "Air China",
    "CES": "China Eastern",
    "CSN": "China Southern",
    "HVN": "Vietnam Airlines",
    "SIA": "Singapore Airlines",
    "PAL": "Philippine Airlines",
    "QFA": "Qantas",
    "ANZ": "Air New Zealand",
    "FJI": "Fiji Airways",
}


def airline_name(callsign):
    """The airline for a callsign like "UAL1436", or None if it isn't an airline callsign
    in the table. Airline callsigns are 3 letters followed by the flight number."""
    if len(callsign) < 4 or not callsign[:3].isalpha() or not callsign[3].isdigit():
        return None
    return AIRLINES.get(callsign[:3].upper())
