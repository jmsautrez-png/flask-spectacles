"""Matching engine: score spectacle companies against calls for tender."""

import re
from datetime import datetime

from constants import (
    SPECIALITES, ANIMATIONS, EVENEMENTS, LIEUX, REGIONS_FRANCE, REGIONS_VOISINES,
    PUBLIC_CIBLE_CODES_VALIDES, LABELS_QUALITE_NEUTRES,
    normalize_lieux_csv, LIEU_TOUT_TERRAIN,
)
from utils.geo import distance_km, distance_km_approx, distance_km_objs, distance_score


_DEPT_CODE_RE = re.compile(r"\((\d{2,3}[A-Z]?)\)")


def _dept_code_from(obj):
    """Extrait un code departement (str) depuis un objet ayant 'departement' ou 'code_postal'.

    Priorite : champ 'departement' au format 'Nom (XX)' -> CP (2 chiffres ; 3 pour DOM 97x ; 2A/2B pour la Corse).
    Retourne None si rien d'exploitable.
    """
    if obj is None:
        return None
    dep = (getattr(obj, "departement", None) or "").strip()
    if dep:
        m = _DEPT_CODE_RE.search(dep)
        if m:
            return m.group(1).upper()
    cp = (getattr(obj, "code_postal", None) or "").strip()
    if len(cp) >= 5 and cp.isdigit():
        # DOM : 971..978 -> 3 chiffres. Corse : 2A (20000-20199) ou 2B (20200+), pas de code "20".
        if cp.startswith("97"):
            return cp[:3]
        if cp.startswith("20"):
            return "2A" if cp[:5] < "20200" else "2B"
        return cp[:2]
    return None

# Nombre total d'options par axe (calculé une seule fois au chargement).
# Les spécialités comptent les deux secteurs : Spectacles (SPECIALITES) et Animations.
_TOTAL_SPECS = (
    sum(len(v) for v in SPECIALITES.values())
    + sum(len(v) for v in ANIMATIONS.values())
)
_TOTAL_EVENTS = sum(len(v) for v in EVENEMENTS.values())
_TOTAL_LIEUX = sum(len(v) for v in LIEUX.values())
_TOTAL_REGIONS = len(REGIONS_FRANCE)

# Spécialités saisonnières "Noël" : ne comptent comme match que si la demande
# se situe en novembre ou décembre (mois 11 ou 12). Hors saison, elles sont
# retirées de l'intersection des spécialités.
_NOEL_SPECS = {
    "spectacle de noël",  # ancien libellé conservé pour compatibilité historique
    "spectacle thématique de noël",
    "passage du père noël",
}
_NOEL_MONTHS = {11, 12}


def _demande_month(demande):
    """Retourne le mois (1-12) de la demande à partir de date_debut/dates_horaires.

    Retourne None si aucune date exploitable (dans ce cas, pas d'exclusion saisonnière).
    """
    raw = (getattr(demande, "date_debut", None) or "").strip()
    if not raw:
        raw = (getattr(demande, "dates_horaires", None) or "").strip()
    if not raw:
        return None
    # Format ISO prioritaire : AAAA-MM-JJ
    m = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", raw)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).month
        except ValueError:
            return None
    # Format français : JJ/MM/AAAA
    m = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", raw)
    if m:
        try:
            return datetime(int(m.group(3)), int(m.group(2)), int(m.group(1))).month
        except ValueError:
            return None
    return None


# Lookup case-insensitive pour REGIONS_VOISINES
_REGIONS_VOISINES_LOWER = {k.lower(): [r.lower() for r in v] for k, v in REGIONS_VOISINES.items()}

# --- Compatibilité tranche d'âge ---
# Groupes incompatibles : adulte vs enfant*  →  exclusion totale
_GROUPE_ADULTE = {"adulte", "ad_12", "ad_16"}
_GROUPE_ENFANT = {"enfant", "enfant_2_6", "enfant_5_10", "enfants_2_10",
                  "jp_0_3", "jp_4_8", "jp_7_11", "jp_8_11", "jp_des_3"}
# Valeurs neutres : acceptées avec tout le monde
_GROUPE_NEUTRE = {"familial", "tout public", "fam_2", "fam_3", "fam_8"}
# Groupe "animations diverses" : strict, ne matche qu'avec lui-même
_GROUPE_ANIM_DIV = {"anim_div"}

# Tranches proches (chevauchement partiel)  →  boost doux
_AGE_PROCHES = {
    # Ancien format
    "enfant_2_6":   {"enfant_5_10", "enfants_2_10", "enfant", "jp_0_3", "jp_4_8", "jp_des_3"},
    "enfant_5_10":  {"enfant_2_6",  "enfants_2_10", "enfant", "jp_4_8", "jp_7_11", "jp_8_11", "jp_des_3"},
    "enfants_2_10": {"enfant_2_6",  "enfant_5_10",  "enfant", "jp_4_8", "jp_7_11", "jp_8_11", "jp_des_3"},
    "enfant":       {"enfant_2_6",  "enfant_5_10",  "enfants_2_10", "jp_4_8", "jp_des_3"},
    # Nouveau format (jeune public ou familial)
    "jp_0_3":       {"jp_4_8", "enfant_2_6"},
    "jp_4_8":       {"jp_0_3", "jp_7_11", "jp_8_11", "jp_des_3", "enfant", "enfant_2_6", "enfant_5_10", "enfants_2_10"},
    "jp_7_11":      {"jp_4_8", "jp_8_11", "jp_des_3", "enfant_5_10", "enfants_2_10"},
    "jp_8_11":      {"jp_4_8", "jp_7_11", "jp_des_3", "enfant_5_10", "enfants_2_10"},
    "jp_des_3":     {"jp_4_8", "jp_7_11", "jp_8_11", "enfant", "enfant_2_6", "enfant_5_10", "enfants_2_10"},
    # Ancien format (familial à partir de X / toute la famille)
    "fam_2":        {"jp_0_3", "jp_4_8", "jp_7_11", "jp_8_11", "jp_des_3", "enfant", "familial"},
    "fam_3":        {"fam_8", "fam_2", "jp_des_3"},
    "fam_8":        {"fam_3", "fam_2"},
    # Nouveau format (adulte)
    "ad_12":        {"ad_16", "adulte"},
    "ad_16":        {"ad_12", "adulte"},
    "adulte":       {"ad_12", "ad_16"},
}


def _age_score(show_age_raw, dem_age_raw):
    """Retourne (compatible: bool, bonus: float 0-10).

    compatible=False  →  le spectacle doit être exclu.
    bonus             →  points ajoutés au total (max 10).
    """
    show_age = (show_age_raw or "").strip().lower()
    dem_age  = (dem_age_raw  or "").strip().lower()

    # Si l'un des deux n'est pas renseigné → pas d'exclusion, pas de bonus
    if not show_age or not dem_age:
        return True, 0.0

    # Animations diverses : strict, doit matcher exactement
    if dem_age in _GROUPE_ANIM_DIV or show_age in _GROUPE_ANIM_DIV:
        if show_age == dem_age:
            return True, 10.0
        return False, 0.0

    # Valeurs neutres → toujours compatible, bonus neutre
    if dem_age in _GROUPE_NEUTRE or show_age in _GROUPE_NEUTRE:
        return True, 5.0

    # Incompatibilité adulte ↔ enfant
    if dem_age in _GROUPE_ADULTE and show_age in _GROUPE_ENFANT:
        return False, 0.0
    if dem_age in _GROUPE_ENFANT and show_age in _GROUPE_ADULTE:
        return False, 0.0

    # Correspondance exacte
    if show_age == dem_age:
        return True, 10.0

    # Tranches proches
    if show_age in _AGE_PROCHES.get(dem_age, set()):
        return True, 5.0

    # Même groupe mais pas de correspondance précise → neutre
    return True, 0.0


# ───────────────────────────────────────────────────────────────────
# Budget / Prix (option D : privé, matching uniquement)
# ───────────────────────────────────────────────────────────────────
# Formats de budget côté demande gérés :
#   "À partir de 300 € — Ateliers divers, ..."       → (300, 300)
#   "Moins de 500 €"                                 → (0, 500)
#   "300 à 500 €"                                    → (300, 500)
#   "730 à 930 € — Artiste / spectacle local (...)"  → (730, 930)
#   "150 € / 300 €"                                  → (150, 300)
#   "Plus de 5000 € — Événement d'envergure"         → (5000, 999999)
#   "930 à 1200 € — Spectacle standard"              → (930, 1200)
_NUM_RE = re.compile(r"(\d[\d\s]*)")


def _parse_budget(budget_str):
    """Retourne (min, max) en euros ou (None, None) si inparsable."""
    if not budget_str:
        return (None, None)
    s = budget_str.strip().lower()
    nums = [int(m.group(1).replace(" ", "")) for m in _NUM_RE.finditer(s)]
    if not nums:
        return (None, None)
    if "à partir de" in s or "a partir de" in s:
        return (nums[0], nums[0])
    if "plus de" in s:
        return (nums[0], 999_999)
    if "moins de" in s:
        return (0, nums[0])
    if " à " in s or " a " in s:
        if len(nums) >= 2:
            return (nums[0], nums[1])
        return (nums[0], nums[0])
    return (nums[0], nums[-1] if len(nums) > 1 else nums[0])


def _budget_compat(show, demande):
    """Évalue la compatibilité budgétaire entre un spectacle et une demande.

    Retourne un dict :
        {'evaluable': bool, 'compatible': bool|None, 'show_min': int|None,
         'show_max': int|None, 'dem_min': int|None, 'dem_max': int|None}

    - evaluable=False  →  prix du show non renseigné OU budget demande inparsable
    - compatible=True  →  l'artiste peut proposer dans le budget de la demande
    - compatible=False →  l'artiste refuse en-dessous du plafond demandé

    Modes :
    - « À partir de » (prix_min seul renseigné, cas moderne) :
        compatible si prix_min ≤ budget_max_demande
    - Fourchette (prix_min + prix_max, données historiques) :
        compatible si chevauchement des intervalles [prix_min, prix_max] ∩ [dem_min, dem_max]
    """
    s_min = getattr(show, "prix_min", None)
    s_max = getattr(show, "prix_max", None)
    if s_min is None and s_max is None:
        return {"evaluable": False, "compatible": None,
                "show_min": None, "show_max": None, "dem_min": None, "dem_max": None}
    # Fallback : si seul prix_max est renseigné, l'utiliser aussi comme plancher
    if s_min is None:
        s_min = s_max

    d_min, d_max = _parse_budget(getattr(demande, "budget", None))
    if d_min is None:
        return {"evaluable": False, "compatible": None,
                "show_min": s_min, "show_max": s_max, "dem_min": None, "dem_max": None}

    if s_max is None or s_max == s_min:
        # Mode « À partir de X € » : compatible si l'artiste peut rentrer dans le plafond
        compatible = s_min <= d_max
    else:
        # Mode fourchette (compatibilité descendante avec les anciennes données) : chevauchement
        compatible = (s_min <= d_max) and (s_max >= d_min)
    return {"evaluable": True, "compatible": compatible,
            "show_min": s_min, "show_max": s_max, "dem_min": d_min, "dem_max": d_max}


def _csv_to_set(value):
    """Convert a CSV string (or None) to a set of stripped, lower-cased, non-empty values."""
    if not value:
        return set()
    return {v.strip().lower() for v in value.split(",") if v.strip()}


# Hiérarchie des spécialités : une fiche taggée avec une variante précise
# (ex. « Spectacle enfant avec de la magie ») couvre aussi son parent générique
# (« Spectacle pour enfant ») du point de vue du matching. Rattrapage automatique
# des fiches taggées uniquement en variante : elles remontent sur les demandes
# génériques sans que la compagnie ait à modifier sa fiche.
# Clés/valeurs en minuscules pour matcher la sortie de `_csv_to_set`.
_SPEC_PARENTS = {
    "spectacle enfant avec de la magie":     "spectacle pour enfant",
    "spectacle enfant avec des chansons":    "spectacle pour enfant",
    "spectacle enfant avec de la danse":     "spectacle pour enfant",
    "spectacle enfant avec du cirque":       "spectacle pour enfant",
    "spectacle enfant clownesque":           "spectacle pour enfant",
    "spectacle enfant avec de l'épée":       "spectacle pour enfant",
    "spectacle enfant avec interactivité":   "spectacle pour enfant",
    "spectacle enfant linguistique":         "spectacle pour enfant",
    "spectacle pour enfant avec des ombres": "spectacle pour enfant",
    "spectacle de rue pour enfant":          "spectacle pour enfant",
}


def _expand_with_parents(specs):
    """Ajoute les catégories parentes aux spécialités d'une fiche (sens fiche→demande uniquement).

    Ne modifie pas l'ensemble d'entrée. Retourne un NOUVEL ensemble étendu.
    Utilisé UNIQUEMENT côté fiche : une demande précise n'est jamais élargie
    à un générique (pour ne pas noyer la mairie de fiches non pertinentes).
    """
    if not specs:
        return specs
    parents = {_SPEC_PARENTS[s] for s in specs if s in _SPEC_PARENTS}
    return specs | parents if parents else specs


def _public_cible_compatible(show, demande):
    """Matching strict Public Cible v2.

    Retourne (compatible: bool, has_data: bool).
    - has_data=False  → la demande n'utilise pas le nouveau format ; l'appelant
                        retombera sur l'ancien filtre age_range.
    - compatible=True → au moins 1 catégorie commune ET au moins 1 sous-option
                        commune (parmi les sous-options des catégories communes).
                        Sans sous-option sur l'un des deux, la catégorie suffit.
                        Les âges ne sont jamais élargis automatiquement.
    """
    dem_cats = _csv_to_set(getattr(demande, "public_categories", None))
    if not dem_cats:
        return True, False  # ancien format, pas de filtre v2
    show_cats = _csv_to_set(getattr(show, "public_categories", None))
    if not show_cats:
        return False, True  # demande v2 mais show pas migré → exclu
    common_cats = dem_cats & show_cats
    if not common_cats:
        return False, True

    dem_subs = _csv_to_set(getattr(demande, "public_sous_options", None))
    show_subs = _csv_to_set(getattr(show, "public_sous_options", None))

    # Restreindre les sous-options aux catégories communes
    allowed_subs = set()
    for cat_code in common_cats:
        for sub in PUBLIC_CIBLE_CODES_VALIDES.get(cat_code, []):
            allowed_subs.add(sub.lower())

    dem_subs_in_common = dem_subs & allowed_subs
    show_subs_in_common = show_subs & allowed_subs

    # Si la demande n'a pas précisé de sous-options pour les catégories communes,
    # la catégorie commune suffit
    if not dem_subs_in_common:
        return True, True
    # Wildcard "polyvalent" : si le show a coché la catégorie sans aucune
    # sous-option dans cette catégorie, on considère qu'il accepte toutes
    # les sous-options de cette catégorie -> match.
    if not show_subs_in_common:
        return True, True
    # Correspondance exacte : une seule case commune suffit (logique OU).
    return bool(dem_subs_in_common & show_subs_in_common), True


def _specificity(n_checked, n_total):
    """Pénalité de spécificité : plus on coche, plus le score est dilué.

    Retourne un coefficient entre 0.5 (tout coché) et 1.0 (très ciblé).
    Formule : 1 - 0.5 × (n_checked / n_total)
    """
    if n_total == 0:
        return 1.0
    return 1.0 - 0.5 * (n_checked / n_total)


def compute_score(show, demande):
    """Return a dict with per-axis scores and a total score (0-100).

    Axes:
      - specialites  (weight 50)
      - region       (weight 30)
      - lieux        (weight 20)
      + age_range / public cible   bonus +0/+5/+10 (hors pondération principale)
      (L'axe « evenements » n'est plus pondéré : conservé seulement pour info.)

    Each axis yields a ratio [0..1] = (|intersection| / |demande tags|) × specificity.
    The specificity penalty penalises companies that check too many boxes:
      specificity = 1 - 0.5 × (n_checked / total_options)
    Region matching: exact region = 1.0, neighbour region = 0.5, else 0.
    Age range: incompatible → excluded (returns compatible=False); exact → +10; proche → +5.
    """
    show_specs = _csv_to_set(show.specialites)
    # Élargit une fiche « variante précise » à son parent générique
    # (ex. « avec magie » → couvre aussi « Spectacle pour enfant »).
    show_specs = _expand_with_parents(show_specs)
    # Lieux : normalisés vers les buckets simplifiés (compat. anciens libellés)
    show_lieux = {b.lower() for b in normalize_lieux_csv(show.lieux_intervention)}
    show_regions = _csv_to_set(show.regions_intervention)

    dem_specs = _csv_to_set(demande.specialites_recherchees)
    dem_lieux = {b.lower() for b in normalize_lieux_csv(demande.lieux_souhaites)}
    dem_region = (demande.region or "").strip().lower()

    # -- Tranche d'âge (filtre dur + bonus hors pondération) --
    age_compatible, age_bonus = _age_score(
        getattr(show, "age_range", None),
        getattr(demande, "age_range", None),
    )

    # -- Public Cible v2 (matching strict catégories + sous-options) --
    public_compatible, public_v2_used = _public_cible_compatible(show, demande)
    if public_v2_used:
        # Le format v2 est utilisé sur la demande : il prend le pas sur age_range
        age_compatible = public_compatible
        if public_compatible:
            age_bonus = 10.0
        else:
            age_bonus = 0.0

    # -- Spécialités (50%) --
    # Sémantique OR : organisateur cochant plusieurs catégories est ouvert à n'importe laquelle.
    # On normalise par min(dem, show) pour ne pas pénaliser un show spécialisé sur 1 seule
    # catégorie quand la demande en coche 10 (sinon ratio = 1/10 = 10%, faussement bas).
    if dem_specs:
        inter = show_specs & dem_specs
        # Exclusion saisonnière : hors novembre/décembre, les spectacles de Noël
        # ne comptent pas comme correspondance. Si la date de la demande est connue
        # et hors saison, on retire ces spécialités de l'intersection.
        dem_month = _demande_month(demande)
        if dem_month is not None and dem_month not in _NOEL_MONTHS:
            inter = {s for s in inter if s.strip().lower() not in _NOEL_SPECS}
        if inter:
            match_ratio = min(1.0, len(inter) / max(1, min(len(dem_specs), len(show_specs))))
        else:
            match_ratio = 0.0
        spec_ratio = match_ratio * _specificity(len(show_specs), _TOTAL_SPECS)
    else:
        spec_ratio = 1.0 if show_specs else 0.5

    # -- Lieux (20%) --
    # Option « Tout terrain » : un artiste qui la coche joue partout → score lieu
    # maximal quel que soit le lieu demandé. Sinon on récompense l'intersection
    # directe (pas de pénalité de spécificité : cocher plusieurs lieux = flexible).
    if LIEU_TOUT_TERRAIN.lower() in show_lieux:
        lieu_ratio = 1.0
    elif dem_lieux:
        inter = show_lieux & dem_lieux
        if inter:
            lieu_ratio = min(1.0, len(inter) / max(1, min(len(dem_lieux), len(show_lieux))))
        else:
            lieu_ratio = 0.0
    else:
        # L'organisateur ne précise pas le lieu → on ne pénalise pas.
        lieu_ratio = 1.0 if show_lieux else 0.5

    # -- Région / Distance (30%) --
    # Strategie hybride :
    # 1) Si on a les CP demandeur ET cie  -> score base sur la distance km (Haversine).
    # 2) Sinon, fallback sur la region native de la cie (User.region) avec regle stricte.
    # 3) Sinon, fallback sur regions_intervention (ancien comportement, score divise).
    show_location = (getattr(show, "location", None) or "").strip().lower()
    show_couvre_france = (
        "toute la france" in show_location
        or "france entiere" in show_location
        or "france entière" in show_location
    )

    portee_nationale = getattr(demande, "portee_nationale", True)
    region_compatible = True

    # Recuperer les CP des deux cotes (compagnie via show.user)
    dem_cp = (getattr(demande, "code_postal", None) or "").strip() or None
    show_user = getattr(show, "user", None)
    cie_cp = (getattr(show_user, "code_postal", None) or "").strip() if show_user else None
    cie_region = (getattr(show_user, "region", None) or "").strip().lower() if show_user else ""
    # Fallback: si pas de region utilisateur (orphelin ou compte incomplet),
    # on utilise la region renseignee directement sur le spectacle.
    if not cie_region:
        cie_region = (getattr(show, "region", None) or "").strip().lower()

    # Lat/lon en base prioritaires (0 appel réseau), sinon CP via API. Pas de condition
    # sur le CP : une compagnie géolocalisée sans CP doit aussi avoir sa distance.
    distance = distance_km_objs(demande, show_user if show_user else show)

    # Codes departement (depuis champ departement "Nom (XX)" ou CP)
    dem_dept = _dept_code_from(demande)
    cie_dept = _dept_code_from(show_user) or _dept_code_from(show)

    # Distance approximative pour AFFICHAGE (jamais utilisee pour le score/filtre).
    # Si on n'a pas de CP des deux cotes, on tente un fallback centroide departemental.
    distance_display = distance
    distance_approx = False
    if distance_display is None:
        d_approx, is_approx = distance_km_approx(
            dem_cp, cie_cp, dem_dept, cie_dept,
            obj_a=demande, obj_b=show_user if show_user else show,
        )
        if d_approx is not None:
            distance_display = d_approx
            distance_approx = is_approx

    # Cause de l'absence de km (affichee dans la liste admin) : aucune localisation sur le
    # compte, ou localisation presente mais position introuvable (API geo KO, CP inconnu).
    distance_reason = None
    if distance_display is None:
        company = show_user if show_user else show
        has_coords = (
            getattr(company, "latitude", None) is not None
            and getattr(company, "longitude", None) is not None
        )
        distance_reason = "geo_indisponible" if (has_coords or cie_dept) else "cp_manquant"

    if show_couvre_france:
        # Le spectacle se deplace partout : score regional max
        region_ratio = 1.0
        # MAIS le choix "ma region uniquement" de l'organisateur prime : un artiste
        # national reste exclu s'il est trop loin (> 250 km) ou hors region quand la
        # demande est strictement regionale.
        if portee_nationale is False:
            if distance is not None and distance > 250:
                region_compatible = False
            elif distance is None and cie_region and dem_region and cie_region != dem_region:
                region_compatible = False
    elif distance is not None:
        # Cas ideal : score distance pur, pas de penalite de specificite
        region_ratio = distance_score(distance)
        # Filtre dur : > 250 km -> exclu UNIQUEMENT pour les demandes regionales.
        # Si l'organisateur accepte "toute la France", on ne filtre pas par distance
        # (le score region_ratio penalise deja les longues distances).
        if distance > 250 and portee_nationale is False:
            region_compatible = False
    elif dem_dept and cie_dept and dem_dept == cie_dept:
        # Meme departement : tres bon score sans avoir les CP precis
        region_ratio = 0.95
    elif cie_region and dem_region:
        # Fallback region native : strict si meme region, sinon voisine = 0.5
        if cie_region == dem_region:
            region_ratio = 1.0
        else:
            neighbours = set(_REGIONS_VOISINES_LOWER.get(dem_region, []))
            region_ratio = 0.5 if cie_region in neighbours else 0.0
        # Filtre dur "regional uniquement" : region differente -> exclu
        if portee_nationale is False and cie_region != dem_region:
            region_compatible = False
    elif show_regions and dem_region:
        # Dernier recours : ancien comportement avec regions_intervention CSV
        if dem_region in show_regions:
            region_ratio = 1.0
        else:
            neighbours = set(_REGIONS_VOISINES_LOWER.get(dem_region, []))
            region_ratio = 0.5 if (show_regions & neighbours) else 0.0
        region_ratio *= _specificity(len(show_regions), _TOTAL_REGIONS)
        if portee_nationale is False and dem_region not in show_regions:
            region_compatible = False
    elif not dem_region:
        region_ratio = 0.5
    else:
        # Aucune info geo cote cie -> score nul ; exclu si regional uniquement
        region_ratio = 0.0
        if portee_nationale is False:
            region_compatible = False

    # Score pondéré : spécialités 50 %, région 30 %, lieux 20 %.
    # L'axe « événements » a été retiré du score (simplification) : spécialité +
    # public ciblé (filtre) + lieu + région suffisent pour un bon matching.
    total = (spec_ratio * 50 + region_ratio * 30 + lieu_ratio * 20)
    # Bonus tranche d'âge (hors pondération principale, max +10)
    total = min(100.0, total + age_bonus)
    # Bonus labels qualité (admin) : +3 par label, plafonné à +6.
    # Les labels neutres (ex. « édition libre ») sont informatifs : aucun bonus.
    label_set = _csv_to_set(getattr(show, "labels", None)) - LABELS_QUALITE_NEUTRES
    label_bonus = min(6.0, 3.0 * len(label_set))
    if label_bonus:
        total = min(100.0, total + label_bonus)

    return {
        "total": round(total, 1),
        "specialites": round(spec_ratio * 100, 1),
        "lieux": round(lieu_ratio * 100, 1),
        "region": round(region_ratio * 100, 1),
        "distance_km": round(distance, 1) if distance is not None else None,
        "distance_km_display": round(distance_display, 1) if distance_display is not None else None,
        "distance_approx": distance_approx,
        "distance_reason": distance_reason,
        "dem_dept": dem_dept,
        "cie_dept": cie_dept,
        "age_compatible": age_compatible,
        "age_bonus": age_bonus,
        "region_compatible": region_compatible,
        "matching_specs": show_specs & dem_specs,
        "matching_lieux": show_lieux & dem_lieux,
        "budget": _budget_compat(show, demande),
    }


def find_matching_shows(demande, all_shows, min_score=1):
    """Return a list of (show, score_dict) sorted by total score desc.

    Only shows with total >= min_score are included.
    If the demande specifies specialites, shows with 0% specialites match
    are excluded (they matched only on generic criteria like events/lieux).
    Budget-incompatible shows are kept but ranked at the bottom
    (option B : affichés en bas avec badge « Budget supérieur »).
    """
    dem_specs = _csv_to_set(demande.specialites_recherchees)
    results = []
    for show in all_shows:
        # Exclure totalement les spectacles « hors sélection » (label neutre,
        # ex. « édition libre ») : ils ne reçoivent jamais d'appel d'offres.
        if _csv_to_set(getattr(show, "labels", None)) & LABELS_QUALITE_NEUTRES:
            continue
        score = compute_score(show, demande)
        # Exclure les shows incompatibles avec la tranche d'âge
        if not score["age_compatible"]:
            continue
        # Exclure les shows hors région si l'organisateur veut du régional uniquement
        if not score.get("region_compatible", True):
            continue
        if score["total"] >= min_score:
            # Exclure les shows sans aucun match sur les spécialités
            # quand la demande en spécifie (critère principal à 40%)
            if dem_specs and score["specialites"] == 0:
                continue
            results.append((show, score))
    # Tri : d'abord compatibles budget (ou non évaluables = inconnus = traités comme neutres),
    # puis hors-budget en bas. Au sein de chaque groupe, tri par score desc.
    def _sort_key(item):
        _show, _score = item
        _bud = _score.get("budget") or {}
        # Priorité 0 = compatible/inconnu (afficher en haut), 1 = hors budget (en bas)
        _priority = 1 if (_bud.get("evaluable") and _bud.get("compatible") is False) else 0
        return (_priority, -_score["total"])
    results.sort(key=_sort_key)
    return results
