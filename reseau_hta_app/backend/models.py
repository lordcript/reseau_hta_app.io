# backend/models.py
from sqlalchemy import Column, Integer, String, Boolean, ForeignKey
from sqlalchemy.orm import declarative_base, relationship, sessionmaker
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.sql.expression import func
from geopy.distance import geodesic
import math

Base = declarative_base()

class PosteSource(Base):
    __tablename__ = 'postes_source'
    id = Column(Integer, primary_key=True, index=True)
    nom = Column(String)
    latitude = Column(String)
    longitude = Column(String)
    feeders = relationship("Feeder", back_populates="poste_source")

class Feeder(Base):
    __tablename__ = 'feeders'
    id = Column(Integer, primary_key=True, index=True)
    nom = Column(String)
    poste_source_id = Column(Integer, ForeignKey('postes_source.id'))
    poste_source = relationship("PosteSource", back_populates="feeders")
    troncons = relationship("Troncon", back_populates="feeder")

class Troncon(Base):
    __tablename__ = 'troncons'
    id = Column(Integer, primary_key=True, index=True)
    nom = Column(String)
    lat_debut = Column(String)
    lon_debut = Column(String)
    lat_fin = Column(String)
    lon_fin = Column(String)
    feeder_id = Column(Integer, ForeignKey('feeders.id'))
    feeder = relationship("Feeder", back_populates="troncons")
    is_derivation = Column(Boolean, default=False)
    numero_derivation = Column(Integer, default=0)
    type_reseau = Column(String)

    def calculer_longueur(self):
        start_coords = (float(self.lat_debut), float(self.lon_debut))
        end_coords = (float(self.lat_fin), float(self.lon_fin))
        return geodesic(start_coords, end_coords).km
    
# Dans backend/models.py
from datetime import datetime

# ... (vos classes existantes) ...


# Dans backend/models.py
# ...
class Mesure(Base):
    __tablename__ = 'mesures'
    id = Column(Integer, primary_key=True, index=True)
    date_mesure = Column(String, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    nom_technicien = Column(String)
    impedance_defaut = Column(String)
    feeder_id = Column(Integer, ForeignKey('feeders.id'))
    feeder = relationship("Feeder")
    tension = Column(String) # Nouvelle colonne pour la tension
    puissance = Column(String) # Nouvelle colonne pour la puissance
    ligne_affectee = Column(String) # Nouvelle colonne pour la ligne
    resultat = Column(String)