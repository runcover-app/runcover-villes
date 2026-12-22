# runcover-villes

Rues et îlots par commune pour l'app Runcover, sous forme de fichiers statiques versionnés
(un fichier compressé par commune, un `manifest.json` et un `index.json` des emprises), publiés dans les Releases.

Données : © les contributeurs d'OpenStreetMap (ODbL) et Ville de Paris (licence ouverte).

Licence : ces fichiers sont une base de données dérivée d'OpenStreetMap, mise à disposition sous Open Database License (ODbL) 1.0 : https://opendatacommons.org/licenses/odbl/1-0/ - Mention et détails : https://www.openstreetmap.org/copyright

## Format (version 1)

Coordonnées en Lambert-93 (EPSG:2154), entières, relatives à `origin` (en mètres).

- `names` : noms de rues
- `segments` : `[id, longueur en mm, indice du nom (-1 sans nom), [zones], [x, y, x, y… en mm]]`
- `blocks` : `[id, tour en dm, [rues], [longueurs en dm], [[x, y… en dm] par anneau]]`
