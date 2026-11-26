"""Synthetic people for demo data. Every name and number here is invented."""

FIRST_NAMES = [
    "Amina", "Brian", "Cynthia", "Daniel", "Esther", "Felix", "Grace", "Hassan", "Irene", "Joseph",
    "Kevin", "Lilian", "Moses", "Nancy", "Omar", "Purity", "Quentin", "Rose", "Samuel", "Tabitha",
    "Ule", "Vivian", "Wanjiru", "Xavier", "Yusuf", "Zawadi", "Achieng", "Baraka", "Chebet", "Dennis",
    "Eunice", "Faith", "George", "Halima", "Isaac", "Janet", "Kamau", "Linet", "Mercy", "Njeri",
    "Otieno", "Pauline", "Rehema", "Salma", "Teresia", "Victor", "Wekesa", "Zainab",
]  # fmt: skip

LAST_NAMES = [
    "Abdi", "Barasa", "Chege", "Dhillon", "Ekai", "Fundi", "Gitau", "Hussein", "Imbuga", "Juma",
    "Kariuki", "Langat", "Mutua", "Njoroge", "Ochieng", "Pesa", "Rotich", "Simiyu", "Tanui", "Wafula",
    "Wambui", "Kiprono", "Mwangi", "Odhiambo", "Karanja", "Maina", "Nyambura", "Opiyo", "Mohamed", "Cheruiyot",
]  # fmt: skip

# Hourly arrival rates (patients per hour) shaped like a real clinic day: a busy mid-morning.
HOURLY_RATES = {8: 12, 9: 22, 10: 26, 11: 20, 12: 11, 13: 9, 14: 11, 15: 9, 16: 5}

LINE_MIX = [("G", 0.68), ("M", 0.10), ("P", 0.22)]
PRIORITY_MIX = [("routine", 0.81), ("urgent", 0.16), ("emergency", 0.03)]
MEAN_SERVICE_MINUTES = {"G": 9.0, "M": 12.0, "P": 9.0}
