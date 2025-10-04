import networkx as nx

def build_graph(lines):
    """Construire un graphe réseau à partir des tronçons."""
    G = nx.Graph()
    for line in lines:
        coords = line['Coordonnées']
        for i in range(len(coords)-1):
            G.add_edge(coords[i], coords[i+1], line=line['Nom'], color=line['Style'].get('line_color', '#0000ff'))
    return G

def find_path_to_feeder(G, poste_coords, feeder_color, lines):
    """Trouver le chemin du poste au feeder en suivant la couleur du feeder."""
    # Chercher un point sur une ligne de la couleur du feeder
    feeder_points = []
    for l in lines:
        if l['Style'].get('line_color') == feeder_color:
            feeder_points.extend(l['Coordonnées'])

    # plus court chemin jusqu’à un feeder
    shortest_path = None
    for target in feeder_points:
        try:
            path = nx.shortest_path(G, source=poste_coords, target=target)
            if shortest_path is None or len(path) < len(shortest_path):
                shortest_path = path
        except:
            continue
    return shortest_path
