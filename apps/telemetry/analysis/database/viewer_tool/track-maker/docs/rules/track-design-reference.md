# Formula SAE track design reference

Source: **Formula SAE Rules 2027, Version 1.0, 1 September 2026**; retrieved 29 November 2026.

- [Official rulebook, saved in this project](FSAE_Rules_2027_V1.pdf)
- [Official PDF download](https://www.fsaeonline.com/cdsweb/gen/DownloadDocument.aspx?DocumentID=da79bcb4-0935-4f7b-83d7-0dbb8ce68d38)
- [Official resources and future revisions](https://www.fsaeonline.com/cdsweb/gen/DocumentResources.aspx)

This is a course-design digest. The PDF contains the complete rules, procedures, penalties, and diagrams. Page references below are the PDF's printed page numbers. This reference uses Formula SAE rules; Formula Student and Driverless supplements can differ.

## Autocross — D.11.1, pages 139–140

| Parameter | Specification |
| --- | --- |
| Target average speed | 40–48 km/h |
| Straight bounded by hairpins | Maximum 60 m |
| Straight bounded by wide turns | Maximum 45 m |
| Constant turn diameter | 23–45 m |
| Hairpin outside diameter | At least 9 m |
| Straight-line slalom spacing | 7.62–12.19 m |
| Minimum course width | 3.5 m |
| Approximate run length | 0.80 km |

Chicanes, compound turns, and tightening turns are permitted features. D.11.1.2 allows organizer adjustments for the venue.

## Endurance — D.12.2, page 141

| Parameter | Specification |
| --- | --- |
| Format / total distance | Closed circuit, multiple laps; approximately 22 km |
| Target average / approximate top speed | 48–57 / 105 km/h |
| Straight bounded by hairpins | Maximum 77 m |
| Straight bounded by wide turns | Maximum 61 m |
| Constant turn diameter | 30–54 m |
| Hairpin outside diameter | At least 9 m |
| Straight-line slalom spacing | 9–15 m |
| Minimum course width | 4.5 m |
| Passing provision | Several designated zones |

D.12.2.3 permits venue-specific deviations. Total event distance is not a single-lap target. D.12.1 prohibits wheel-to-wheel racing and reversing.

## Acceleration — D.9.1, pages 136–137

75 m timed straight on flat pavement; at least 4.9 m between the inner edges of boundary-cone bases. Edge cones are approximately 6 m apart; their pavement locations are unmarked. See D.9.2.3 for the 0.30 m staging offset.

## Skidpad — D.10.1, pages 137–138

Figure eight: centers 18.25 m apart; inner/outer diameters 15.25/21.25 m; driving band 3 m. Each inner circle has 16 or 17 cones; each outer circle has 13. Follow the page 138 diagram for openings, entry/exit gates, and chalk placement; a uniform full-circle cone pattern is insufficient. D.10.2.3 specifies two right-circle laps followed by two left-circle laps, timing the second lap on each side.

## Applying this to Track Maker

- The current 11.5 ft default is 3.5052 m. It is close to the autocross minimum and below the endurance minimum. Cone-center distance alone does not demonstrate usable course width.
- Keep diameter and radius distinct. The hairpin value is an outside diameter, not a centerline radius.
- Slalom spacing describes successive slalom cones, not gate width.
- Estimated map scale, interpolated outlines, and gate-to-gate distances do not certify physical width, turn geometry, or driven distance. Check the actual site and event instructions before using a layout.
- The editor offers a rigid skidpad preset based on D.10.1; its scale and map-boundary checks protect the template dimensions. This does not validate the pavement, clearances, chalk marking, or event approval.
