"""Outils géographiques : distance orthodromique, cap, points intermédiaires, polygones."""
from math import asin, atan2, cos, degrees, radians, sin, sqrt

R_NM = 3440.065  # rayon terrestre moyen en milles nautiques


def distance_nm(lat1, lon1, lat2, lon2):
    """Distance orthodromique (formule de haversine), en NM."""
    p1, p2 = radians(lat1), radians(lat2)
    dp, dl = p2 - p1, radians(lon2 - lon1)
    a = sin(dp / 2) ** 2 + cos(p1) * cos(p2) * sin(dl / 2) ** 2
    return 2 * R_NM * asin(sqrt(a))


def bearing_deg(lat1, lon1, lat2, lon2):
    """Cap initial de (1) vers (2), en degrés dans [0, 360)."""
    p1, p2 = radians(lat1), radians(lat2)
    dl = radians(lon2 - lon1)
    y = sin(dl) * cos(p2)
    x = cos(p1) * sin(p2) - sin(p1) * cos(p2) * cos(dl)
    return (degrees(atan2(y, x)) + 360) % 360


def cross_track_nm(lat, lon, lat1, lon1, lat2, lon2):
    """Écart latéral (valeur absolue, NM) du point à l'orthodromie (1)-(2)."""
    d13 = distance_nm(lat1, lon1, lat, lon) / R_NM
    t13 = radians(bearing_deg(lat1, lon1, lat, lon))
    t12 = radians(bearing_deg(lat1, lon1, lat2, lon2))
    return abs(asin(sin(d13) * sin(t13 - t12))) * R_NM


def sample_segment(lat1, lon1, lat2, lon2, n=60):
    """n points régulièrement espacés sur le segment (interpolation linéaire en
    latitude/longitude : suffisant pour des tronçons de moins de 300 NM)."""
    return [
        (lat1 + (lat2 - lat1) * k / (n - 1), lon1 + (lon2 - lon1) * k / (n - 1))
        for k in range(n)
    ]


def point_in_polygon(lat, lon, polygon):
    """Test du rayon : polygon est une liste de sommets [lat, lon]."""
    inside = False
    n = len(polygon)
    for i in range(n):
        la1, lo1 = polygon[i]
        la2, lo2 = polygon[(i + 1) % n]
        if (la1 > lat) != (la2 > lat):
            if lon < lo1 + (lat - la1) * (lo2 - lo1) / (la2 - la1):
                inside = not inside
    return inside


def fraction_inside(lat1, lon1, lat2, lon2, polygon, n=60):
    """Part du tronçon située dans le polygone (0 à 1)."""
    pts = sample_segment(lat1, lon1, lat2, lon2, n)
    return sum(point_in_polygon(la, lo, polygon) for la, lo in pts) / n
