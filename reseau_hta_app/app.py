import streamlit as st
import pandas as pd
import folium
import xml.etree.ElementTree as ET
from streamlit_folium import st_folium
from geopy.distance import geodesic
from datetime import datetime, timedelta
import networkx as nx

# ---------------- CONFIG ----------------
st.set_page_config(page_title="Analyse du Réseau HTA", layout="wide")

# ---------------- SESSION STATE ----------------
if 'df_kml' not in st.session_state: st.session_state.df_kml = pd.DataFrame()
if 'lines' not in st.session_state: st.session_state.lines = []
if 'highlighted_lines' not in st.session_state: st.session_state.highlighted_lines = []
if 'highlighted_points' not in st.session_state: st.session_state.highlighted_points = []
if 'map_focus' not in st.session_state: st.session_state.map_focus = None
if 'defaut_point' not in st.session_state: st.session_state.defaut_point = None
if 'highlight_start_time' not in st.session_state: st.session_state.highlight_start_time = None
if 'defaut_distance' not in st.session_state: st.session_state.defaut_distance = None

# ---------------- UTILS ----------------
def kml_color_to_hex(kml_color):
    if kml_color is None or len(kml_color) < 8:
        return '#808080'
    return f'#{kml_color[6:8]}{kml_color[4:6]}{kml_color[2:4]}'

def parse_kml(uploaded_file):
    tree = ET.parse(uploaded_file)
    root = tree.getroot()
    ns = {'kml': 'http://www.opengis.net/kml/2.2'}

    styles, points, lines = {}, [], []

    for style in root.findall('.//kml:Style', ns):
        style_id = style.get('{http://www.opengis.net/kml/2.2}id')
        if style_id:
            info = {}
            line_style = style.find('.//kml:LineStyle', ns)
            if line_style is not None:
                col = line_style.find('kml:color', ns)
                if col is not None: info['line_color'] = kml_color_to_hex(col.text.strip())
            styles[f'#{style_id}'] = info

    for pm in root.findall('.//kml:Placemark', ns):
        name = pm.find('kml:name', ns).text if pm.find('kml:name', ns) is not None else "Inconnu"
        style_url = pm.find('kml:styleUrl', ns).text if pm.find('kml:styleUrl', ns) is not None else None
        style = styles.get(style_url, {})

        point = pm.find('.//kml:Point', ns)
        if point is not None:
            coords = point.find('kml:coordinates', ns).text.strip().split(',')
            if len(coords) >= 2:
                lon, lat = float(coords[0]), float(coords[1])
                points.append({'Nom': name, 'Latitude': lat, 'Longitude': lon, 'Style': style})

        line = pm.find('.//kml:LineString', ns)
        if line is not None:
            coords_str = line.find('kml:coordinates', ns).text.strip()
            coords = [(float(c.split(',')[1]), float(c.split(',')[0])) for c in coords_str.split() if len(c.split(',')) >= 2]
            dist = sum(geodesic(coords[i], coords[i+1]).km for i in range(len(coords)-1))
            lines.append({'Nom': name, 'Coordonnées': coords, 'Distance_km': round(dist, 2), 'Style': style})

    return pd.DataFrame(points), lines

def build_graph(lines):
    G = nx.Graph()
    for line in lines:
        coords = line['Coordonnées']
        for i in range(len(coords)-1):
            G.add_edge(coords[i], coords[i+1], line=line['Nom'], color=line['Style'].get('line_color', '#0000ff'))
    return G

def find_path_to_feeder(G, poste_coords, feeder_color, lines):
    feeder_points = []
    for l in lines:
        if l['Style'].get('line_color') == feeder_color:
            feeder_points.extend(l['Coordonnées'])

    shortest_path = None
    for target in feeder_points:
        try:
            path = nx.shortest_path(G, source=poste_coords, target=target)
            if shortest_path is None or len(path) < len(shortest_path):
                shortest_path = path
        except:
            continue
    return shortest_path

def find_defect_position(path_coords, D_defaut):
    dist_cumul = 0
    for i in range(len(path_coords)-1):
        seg_len = geodesic(path_coords[i], path_coords[i+1]).km
        if dist_cumul + seg_len >= D_defaut:
            frac = (D_defaut - dist_cumul) / seg_len
            lat = path_coords[i][0] + (path_coords[i+1][0] - path_coords[i][0]) * frac
            lon = path_coords[i][1] + (path_coords[i+1][1] - path_coords[i][1]) * frac
            return (lat, lon), D_defaut
        dist_cumul += seg_len
    return path_coords[-1], dist_cumul

# ---------------- UI ----------------
st.title("Projet Réseau HTA")

# Import KML
st.header("1. Importation du fichier KML")
uploaded_file = st.file_uploader("Fichier KML", type=["kml"])
if uploaded_file:
    df_kml, lines = parse_kml(uploaded_file)
    st.session_state.df_kml, st.session_state.lines = df_kml, lines
    st.success("KML importé ✅")
    st.dataframe(df_kml)

with st.sidebar:
    st.header("Outils")

    tiles = {
        "Esri Satellite": "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        "OpenStreetMap": "OpenStreetMap",
        "Carto Positron": "CartoDB positron"
    }
    selected_tile = st.selectbox("Fond de carte :", list(tiles.keys()))

    # Recherche poste
    st.subheader("Recherche poste")
    search_poste = st.text_input("Nom du poste :")
    if st.button("Chercher poste"):
        if not st.session_state.df_kml.empty and search_poste:
            match = st.session_state.df_kml[st.session_state.df_kml['Nom'].str.contains(search_poste, case=False, na=False)]
            if not match.empty:
                poste = match.iloc[0]
                st.session_state.highlighted_points = [poste['Nom']]
                st.session_state.map_focus = (poste['Latitude'], poste['Longitude'])

                G = build_graph(st.session_state.lines)
                connected = [l for l in st.session_state.lines if (poste['Latitude'], poste['Longitude']) in l['Coordonnées']]
                if connected:
                    feeder_color = connected[0]['Style'].get('line_color')
                    path = find_path_to_feeder(G, (poste['Latitude'], poste['Longitude']), feeder_color, st.session_state.lines)
                    if path:
                        st.session_state.highlighted_lines = []
                        for i in range(len(path)-1):
                            for l in st.session_state.lines:
                                if path[i] in l['Coordonnées'] and path[i+1] in l['Coordonnées']:
                                    st.session_state.highlighted_lines.append(l['Nom'])
                        st.session_state.highlight_start_time = datetime.now()
                st.rerun()

    # Calcul défaut
    st.subheader("Calcul défaut")
    tension = st.number_input("Tension (kV)", 1.0, 100.0, 30.0, 0.1)
    temps = st.number_input("Temps déclenchement (s)", 0.001, 1.0, 0.02, 0.001)
    resistance = st.number_input("Résistance (Ω)", 0.0, 100.0, 15.0, 0.1)

    if st.button("Localiser défaut"):
        if st.session_state.highlighted_lines:
            path_coords = []
            for l in st.session_state.lines:
                if l['Nom'] in st.session_state.highlighted_lines:
                    path_coords.extend(l['Coordonnées'])

            v = 3e5  # vitesse approx. en km/s
            D_defaut = (v * temps) / 2000.0
            seuil = 20.0
            if resistance <= seuil:
                def_pos, exact_dist = find_defect_position(path_coords, D_defaut)
                st.session_state.defaut_point = def_pos
                st.session_state.defaut_distance = exact_dist
                st.session_state.map_focus = def_pos
                st.success(f"⚡ Défaut à {exact_dist:.2f} km du poste sélectionné")
            else:
                st.error("Défaut haute impédance, non localisé")

# --- Carte ---
st.header("2. Carte du réseau")
if not st.session_state.df_kml.empty or st.session_state.lines:
    start_coords = st.session_state.map_focus or [14.47, -14.45]
    m = folium.Map(location=start_coords, zoom_start=14, tiles=tiles[selected_tile], attr=selected_tile)

    # Vérifier durée de signalisation (5 min)
    if st.session_state.highlight_start_time and datetime.now() - st.session_state.highlight_start_time > timedelta(minutes=5):
        st.session_state.highlighted_lines = []

    # Postes
    for _, row in st.session_state.df_kml.iterrows():
        color = row['Style'].get('icon_color', '#808080')
        highlight = row['Nom'] in st.session_state.highlighted_points
        folium.CircleMarker(
            location=[row['Latitude'], row['Longitude']],
            radius=12 if highlight else 6,
            color='yellow' if highlight else color,
            fill=True, fill_color=color, popup=row['Nom']
        ).add_to(m)

    # Lignes
    for line in st.session_state.lines:
        base_color = line['Style'].get('line_color', '#0000ff')
        highlight = line['Nom'] in st.session_state.highlighted_lines
        folium.PolyLine(
            line['Coordonnées'],
            color="#FFA500" if highlight else base_color,  # ORANGE 5 min
            weight=8 if highlight else 3,
            tooltip=f"{line['Nom']} ({line['Distance_km']} km)"
        ).add_to(m)

    # Défaut (point rouge clignotant)
    if st.session_state.defaut_point:
        blink_radius = 8 if datetime.now().second % 2 == 0 else 14
        folium.CircleMarker(
            st.session_state.defaut_point,
            radius=blink_radius,
            color="red",
            fill=True,
            fill_color="red",
            fill_opacity=0.9,
            tooltip=f"⚡ Défaut à {st.session_state.defaut_distance:.2f} km"
        ).add_to(m)

        st.sidebar.success(f"⚡ Défaut localisé à {st.session_state.defaut_distance:.2f} km du poste")

    st_folium(m, width=1200, height=700, key="map")
else:
    st.warning("Importez un KML pour afficher la carte.")
