import os
from fastapi import FastAPI, Depends, HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session
from pydantic import BaseModel
from geopy.distance import geodesic
import math
import json
from datetime import datetime
from typing import Optional, List, Tuple # Ajout de List et Tuple
from collections import defaultdict # NOUVEAU: Pour la création du graphe
import heapq # NOUVEAU: Pour l'algorithme de Dijkstra

# Importation des modèles de données
from models import PosteSource, Feeder, Troncon, Base, Mesure

# Configuration de la base de données
db_path = os.path.join("..", "data", "reseau_hta.db")
engine = create_engine(f'sqlite:///{db_path}', connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# Dépendance pour la session de base de données
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

app = FastAPI()

# Création des tables si elles n'existent pas
Base.metadata.create_all(bind=engine)

# IMPEDANCES UNITAIRES (R + jX)
IMPEDANCES = {
    "AERIENNE": {"R": 0.2, "X": 0.4, "Z_unitaire": math.sqrt(0.2**2 + 0.4**2)},
    "SOUTERRAIN": {"R": 0.1, "X": 0.3, "Z_unitaire": math.sqrt(0.1**2 + 0.3**2)},
}

# --- Modèles Pydantic ---

class PosteSourceBase(BaseModel):
    nom: str
    latitude: str
    longitude: str
    class Config:
        orm_mode = True

class PosteSourceInDB(PosteSourceBase):
    id: int
    class Config:
        orm_mode = True

class FeederBase(BaseModel):
    nom: str
    poste_source_id: int
    class Config:
        orm_mode = True
        
class FeederInDB(FeederBase):
    id: int
    class Config:
        orm_mode = True

class TronconBase(BaseModel):
    nom: str
    lat_debut: str
    lon_debut: str
    lat_fin: str
    lon_fin: str
    feeder_id: int
    is_derivation: bool = False
    numero_derivation: int = 0
    type_reseau: str
    class Config:
        orm_mode = True

class TronconInDB(TronconBase):
    id: int
    class Config:
        orm_mode = True

class CalculDefautRequest(BaseModel):
    impedance_defaut: float
    feeder_id: int

class MesureBase(BaseModel):
    nom_technicien: str
    impedance_defaut: Optional[float] = None
    feeder_id: int
    tension: float
    puissance: float
    ligne_affectee: str
    resultat: Optional[dict] = None
    class Config:
        orm_mode = True
        
class MesureInDB(MesureBase):
    id: int
    date_mesure: str
    class Config:
        orm_mode = True

# NOUVEAU: Modèle de réponse pour le traçage de chemin
class PathTraceResponse(BaseModel):
    path_troncon_ids: List[int] # IDs des tronçons à mettre en rouge
    total_distance_km: float # Distance totale du parcours
    end_node_name: str # Nom du Poste Source atteint
    path_coordinates: List[Tuple[float, float]] # Coordonnées du tracé (lon, lat)

# --- Fonctions utilitaires ---

def calculate_geodesic_distance(lat1, lon1, lat2, lon2):
    """Calcule la distance géodésique en km."""
    try:
        lat1 = float(lat1)
        lon1 = float(lon1)
        lat2 = float(lat2)
        lon2 = float(lon2)
        return geodesic((lat1, lon1), (lat2, lon2)).km
    except (ValueError, TypeError):
        return 0.0

def calculer_impedance_ligne(longueur_km, type_reseau):
    if type_reseau.upper() in IMPEDANCES:
        z_unitaire = IMPEDANCES[type_reseau.upper()]["Z_unitaire"]
        return longueur_km * z_unitaire
    return 0

def coords_to_key(lat, lon):
    """Normalise les coordonnées pour servir de clé de nœud dans le graphe."""
    try:
        lat_f = float(lat)
        lon_f = float(lon)
        return f"{lat_f:.8f},{lon_f:.8f}"
    except (ValueError, TypeError):
        return None

# --- LOGIQUE DE TRACÉ DE CHEMIN (DIJKSTRA) ---

def build_network_graph(db: Session):
    """
    Construit un graphe du réseau où les nœuds sont les coordonnées et les arêtes
    sont les tronçons, pondérés par la longueur géodésique.
    """
    graph = defaultdict(list)
    troncon_map = {}
    key_coords = {}
    
    # 1. Récupérer les Tronçons (arêtes)
    troncons = db.query(Troncon).all()

    for t in troncons:
        troncon_map[t.id] = t
        start_key = coords_to_key(t.lat_debut, t.lon_debut)
        end_key = coords_to_key(t.lat_fin, t.lon_fin)
        
        # Calculer la longueur du tronçon (le poids de l'arête)
        # On utilise le calcul géodésique car la longueur_km n'est pas dans le modèle Pydantic fourni
        distance_km = calculate_geodesic_distance(t.lat_debut, t.lon_debut, t.lat_fin, t.lon_fin)
        
        if not start_key or not end_key or distance_km == 0.0:
            continue

        # Arête bidirectionnelle (stocke: voisin_key, troncon_id, distance)
        graph[start_key].append((end_key, t.id, distance_km))
        graph[end_key].append((start_key, t.id, distance_km))
        
        # Enregistrer toutes les coordonnées pour la reconstruction du chemin
        key_coords[start_key] = (t.lat_debut, t.lon_debut)
        key_coords[end_key] = (t.lat_fin, t.lon_fin)

    # 2. Identifier les Postes Source (nœuds de destination)
    postes = db.query(PosteSource).all()
    poste_keys = set()
    for p in postes:
        p_key = coords_to_key(p.latitude, p.longitude)
        if p_key:
            poste_keys.add(p_key)
            key_coords[p_key] = (p.latitude, p.longitude)
    
    return graph, poste_keys, troncon_map, key_coords

def find_path_to_postesource(start_troncon_id: int, start_is_fin: bool, db: Session):
    """
    Trouve le chemin le plus court (en distance) du nœud de départ non-'poste...' 
    jusqu'au Poste Source le plus proche en utilisant Dijkstra.
    """
    graph, poste_keys, troncon_map, key_coords = build_network_graph(db)
    
    if start_troncon_id not in troncon_map:
        raise ValueError(f"Tronçon ID {start_troncon_id} non trouvé dans la base de données.")

    start_troncon = troncon_map[start_troncon_id]
    
    # Déterminer la clé du nœud de départ réel (le point non-"poste...")
    if start_is_fin: 
        start_key = coords_to_key(start_troncon.lat_fin, start_troncon.lon_fin)
    else: 
        start_key = coords_to_key(start_troncon.lat_debut, start_troncon.lon_debut)
        
    if not start_key or start_key not in graph:
        raise HTTPException(status_code=404, detail="Le point de départ n'est pas connecté au réseau (nœud invalide ou isolé).")

    # Initialisation de Dijkstra
    distances = {node: float('inf') for node in graph}
    previous_edge = {node: None for node in graph}
    distances[start_key] = 0
    pq = [(0, start_key)] # (distance, node_key)

    target_key = None
    
    while pq:
        dist, current_key = heapq.heappop(pq)

        if dist > distances[current_key]:
            continue

        if current_key in poste_keys:
            target_key = current_key
            break # Poste Source le plus proche trouvé

        # Explorer les voisins
        for neighbor_key, troncon_id, distance in graph.get(current_key, []):
            new_dist = dist + distance
            
            if new_dist < distances.get(neighbor_key, float('inf')):
                distances[neighbor_key] = new_dist
                previous_edge[neighbor_key] = (current_key, troncon_id) 
                heapq.heappush(pq, (new_dist, neighbor_key))

    if not target_key:
        raise HTTPException(status_code=404, detail="Impossible de tracer le chemin vers un Poste Source connecté.")

    # Reconstruire le chemin (tronçons et coordonnées)
    path_troncon_ids = []
    path_coord_list_rev = []
    current_key = target_key
    
    while current_key != start_key and previous_edge[current_key]:
        prev_key, troncon_id = previous_edge[current_key]
        
        if troncon_id not in path_troncon_ids:
            path_troncon_ids.append(troncon_id) # Ajouter l'ID du tronçon
        
        lat, lon = key_coords.get(current_key, ("", ""))
        if lat and lon:
            # Format GeoJSON (longitude, latitude)
            path_coord_list_rev.append((float(lon), float(lat))) 
        
        current_key = prev_key
        
    # Ajouter le nœud de départ
    lat_start, lon_start = key_coords.get(start_key, ("", ""))
    if lat_start and lon_start:
        path_coord_list_rev.append((float(lon_start), float(lat_start)))

    # Inverser les listes pour aller du point de départ au Poste Source
    path_troncon_ids.reverse()
    path_coordinates = path_coord_list_rev[::-1]

    # Trouver le nom du Poste Source d'arrivée
    target_postes = db.query(PosteSource).filter(
        PosteSource.latitude == key_coords.get(target_key, ("", ""))[0],
        PosteSource.longitude == key_coords.get(target_key, ("", ""))[1]
    ).first()

    end_node_name = target_postes.nom if target_postes else "Poste Source Inconnu"
    total_distance_km = distances[target_key]
    
    return {
        "path_troncon_ids": path_troncon_ids,
        "total_distance_km": total_distance_km,
        "end_node_name": end_node_name,
        "path_coordinates": path_coordinates
    }

# --- NOUVELLE Route pour le traçage de chemin ---
@app.get("/troncon/trace_path/{start_troncon_id}", response_model=PathTraceResponse)
def trace_path_to_postesource(
    start_troncon_id: int, 
    start_is_fin: bool = False, 
    db: Session = Depends(get_db)
):
    """
    Trace le chemin le plus court (en distance) du nœud de départ (l'extrémité du tronçon)
    jusqu'au Poste Source le plus proche. Le client doit fournir l'ID du tronçon
    et spécifier l'extrémité du tronçon (debut/fin) qui est le point de départ.
    """
    try:
        result = find_path_to_postesource(start_troncon_id, start_is_fin, db)
        return result
        
    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"Erreur de données: {e}")
    except HTTPException:
        raise
    except Exception as e:
        # Loggez l'erreur pour le débogage si nécessaire
        raise HTTPException(status_code=500, detail=f"Erreur interne lors du traçage du chemin: {e}")


# --- Routes pour l'onglet POSTE SOURCE (inchangées) ---
@app.post("/postes/", response_model=PosteSourceBase)
def create_poste_source(poste: PosteSourceBase, db: Session = Depends(get_db)):
    db_poste = PosteSource(
        nom=poste.nom,
        latitude=poste.latitude,
        longitude=poste.longitude
    )
    db.add(db_poste)
    db.commit()
    db.refresh(db_poste)
    return db_poste

@app.get("/postes/", response_model=list[PosteSourceInDB])
def read_postes(db: Session = Depends(get_db)):
    return db.query(PosteSource).all()

# --- Routes pour l'onglet FEEDER (inchangées) ---
@app.post("/feeders/", response_model=FeederBase)
def create_feeder(feeder: FeederBase, db: Session = Depends(get_db)):
    poste_source = db.query(PosteSource).filter(PosteSource.id == feeder.poste_source_id).first()
    if not poste_source:
        raise HTTPException(status_code=404, detail="Poste source non trouvé")
    
    db_feeder = Feeder(nom=feeder.nom, poste_source_id=feeder.poste_source_id)
    db.add(db_feeder)
    db.commit()
    db.refresh(db_feeder)
    return db_feeder

@app.get("/feeders/", response_model=list[FeederInDB])
def read_feeders(db: Session = Depends(get_db)):
    return db.query(Feeder).all()

# --- Routes pour l'onglet TRONÇON (inchangées) ---
@app.post("/troncons/", response_model=TronconBase)
def create_troncon(troncon: TronconBase, db: Session = Depends(get_db)):
    if not all([troncon.lat_debut, troncon.lon_debut, troncon.lat_fin, troncon.lon_fin]):
        raise HTTPException(status_code=400, detail="Les coordonnées de début et de fin ne peuvent pas être vides.")
    
    feeder = db.query(Feeder).filter(Feeder.id == troncon.feeder_id).first()
    if not feeder:
        raise HTTPException(status_code=404, detail="Feeder non trouvé")
    
    db_troncon = Troncon(
        nom=troncon.nom,
        lat_debut=troncon.lat_debut,
        lon_debut=troncon.lon_debut,
        lat_fin=troncon.lat_fin,
        lon_fin=troncon.lon_fin,
        feeder_id=troncon.feeder_id,
        is_derivation=troncon.is_derivation,
        numero_derivation=troncon.numero_derivation,
        type_reseau=troncon.type_reseau
    )
    db.add(db_troncon)
    db.commit()
    db.refresh(db_troncon)
    return db_troncon

@app.get("/troncons/", response_model=list[TronconInDB])
def read_troncons(db: Session = Depends(get_db)):
    return db.query(Troncon).all()

@app.get("/calcul_distance/{troncon_id}")
def get_troncon_distance(troncon_id: int, db: Session = Depends(get_db)):
    troncon = db.query(Troncon).filter(Troncon.id == troncon_id).first()
    if not troncon:
        raise HTTPException(status_code=404, detail="Tronçon non trouvé")
    
    # Utilisation de la méthode de calcul de longueur du modèle (si elle existe) ou calcul géodésique
    try:
        longueur_km = troncon.calculer_longueur()
    except AttributeError:
        # Si la méthode n'existe pas, on utilise le calcul géodésique
        longueur_km = calculate_geodesic_distance(troncon.lat_debut, troncon.lon_debut, troncon.lat_fin, troncon.lon_fin)

    return {"troncon_id": troncon_id, "nom": troncon.nom, "longueur_km": longueur_km}

# --- Onglet CALCULATEUR (inchangé) ---
@app.post("/calcul_defaut", response_model=dict)
def predire_defaut(
    data: CalculDefautRequest,
    db: Session = Depends(get_db)
):
    impedance_defaut = data.impedance_defaut
    feeder_id = data.feeder_id

    feeder = db.query(Feeder).filter(Feeder.id == feeder_id).first()
    if not feeder:
        raise HTTPException(status_code=404, detail="Feeder non trouvé")
    
    troncons = db.query(Troncon).filter(Troncon.feeder_id == feeder_id).order_by(Troncon.id).all()
    
    impedance_cumulee = 0
    for troncon in troncons:
        # Utilisation de la méthode de calcul de longueur du modèle (si elle existe) ou calcul géodésique
        try:
            longueur_troncon_km = troncon.calculer_longueur()
        except AttributeError:
            longueur_troncon_km = calculate_geodesic_distance(troncon.lat_debut, troncon.lon_debut, troncon.lat_fin, troncon.lon_fin)
            
        impedance_troncon = calculer_impedance_ligne(longueur_troncon_km, troncon.type_reseau)
        
        if impedance_defaut <= impedance_cumulee + impedance_troncon:
            impedance_locale = impedance_defaut - impedance_cumulee
            z_unitaire = IMPEDANCES[troncon.type_reseau.upper()]["Z_unitaire"]
            longueur_sur_troncon = impedance_locale / z_unitaire

            start_lat = float(troncon.lat_debut)
            start_lon = float(troncon.lon_debut)
            end_lat = float(troncon.lat_fin)
            end_lon = float(troncon.lon_fin)

            longueur_totale_troncon = longueur_troncon_km
            ratio = longueur_sur_troncon / longueur_totale_troncon
            
            defaut_lat = start_lat + ratio * (end_lat - start_lat)
            defaut_lon = start_lon + ratio * (end_lon - start_lon)

            ligne_affectee = "L1"

            return {
                "message": "Défaut localisé avec succès",
                "troncon_affecte": troncon.nom,
                "feeder_parent": feeder.nom,
                "distance_depuis_le_poste_km": (impedance_defaut / z_unitaire),
                "coordonnees_defaut": {"latitude": defaut_lat, "longitude": defaut_lon},
                "ligne_affectee": ligne_affectee
            }
        
        impedance_cumulee += impedance_troncon
    
    raise HTTPException(status_code=404, detail="Défaut non localisé sur ce feeder.")

# --- Routes pour l'onglet Historique (inchangées) ---
@app.post("/mesures/", response_model=MesureBase)
def create_mesure(mesure: MesureBase, db: Session = Depends(get_db)):
    db_mesure = Mesure(
        nom_technicien=mesure.nom_technicien,
        impedance_defaut=mesure.impedance_defaut,
        feeder_id=mesure.feeder_id,
        tension=mesure.tension,
        puissance=mesure.puissance,
        ligne_affectee=mesure.ligne_affectee,
        resultat=json.dumps(mesure.resultat)
    )
    db.add(db_mesure)
    db.commit()
    db.refresh(db_mesure)
    return mesure

@app.get("/mesures/", response_model=list[MesureInDB])
def read_mesures(db: Session = Depends(get_db)):
    mesures = db.query(Mesure).all()
    # Pydantic a besoin d'une liste de dictionnaires.
    # On doit charger le champ 'resultat' depuis sa représentation JSON.
    for mesure in mesures:
        if mesure.resultat:
            mesure.resultat = json.loads(mesure.resultat)
        mesure.tension = float(mesure.tension) if isinstance(mesure.tension, str) else mesure.tension
        mesure.puissance = float(mesure.puissance) if isinstance(mesure.puissance, str) else mesure.puissance
    return mesures