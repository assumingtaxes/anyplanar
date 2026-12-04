; anyplanar: verbatim copy of Bambu Studio profile key 'layer_change_gcode' for 'Bambu Lab P1S 0.4 nozzle'.
; Source: github.com/bambulab/BambuStudio resources/profiles/BBL (AGPL-3.0). Regenerate with
;   python scripts/fetch_vendor_profiles.py && python scripts/extract_gcode_templates.py
; Placeholders ([x], {x}, {if}) are Bambu/Orca template syntax, filled by the slicer. anyplanar normally
; keeps the already-filled copy from a sliced .gcode.3mf; this file is reference data.
; layer num/total_layer_count: {layer_num+1}/[total_layer_count]
; update layer progress
M73 L{layer_num+1}
M991 S0 P{layer_num} ;notify layer change
