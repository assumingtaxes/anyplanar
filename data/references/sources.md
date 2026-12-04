# Sources (index)

Full annotated discussion: [docs/01-research-survey.md](../../docs/01-research-survey.md) (methods) and
[docs/02-bambu-p1s.md](../../docs/02-bambu-p1s.md) (printer). Retrieved December 2026; "snippet" in the docs
marks claims seen only in search snippets.

## Methods — papers
- Ahlers et al., non-planar Slic3r — [CASE 2019](https://tams-www.informatik.uni-hamburg.de/publications/2019/case_ahlers_2019.pdf), [MSc 2018](https://tams.informatik.uni-hamburg.de/publications/2018/MSc_Daniel_Ahlers.pdf), [project page](https://tams-www.informatik.uni-hamburg.de/research/3d-printing/nonplanar_printing/)
- CurviSlicer, ACM TOG 2019 — [paper](https://cims.nyu.edu/gcl/papers/2019-CurviSlicer.pdf), [page](https://mfx.loria.fr/software/2020/03/23/curvislicer.html), [code](https://github.com/mfx-inria/curvislicer)
- QuickCurve — [arXiv 2406.03966](https://arxiv.org/abs/2406.03966); Double QuickCurve — [EG 2025](https://diglib.eg.org/handle/10.2312/egs20251052)
- Song, Ray, Sokolov, Lefebvre, Anti-aliasing for fused filament deposition (ZAA) — [arXiv 1609.03032](https://arxiv.org/abs/1609.03032), [HAL](https://hal.archives-ouvertes.fr/hal-01400686)
- S³-Slicer — [ACM](https://dl.acm.org/doi/10.1145/3550454.3555516), [code](https://github.com/zhangty019/S3_DeformFDM); Neural Slicer — [arXiv 2404.15061](http://arxiv.org/abs/2404.15061), [code](https://github.com/RyanTaoLiu/NeuralSlicer); S4 — [code](https://github.com/jyjblrd/S4_Slicer)
- RotBot conical slicing — [paper](https://www.researchgate.net/publication/354726760_A_Novel_Slicing_Strategy_to_Print_Overhangs_without_Support_Material), [CNCKitchen/ConicalSlicer](https://github.com/CNCKitchen/ConicalSlicer)
- Curved-layer FDM classics — [Chakraborty CLFDM](https://homes.cs.washington.edu/~ztatlock/599z-17sp/papers/clfdm-chakraborty-cad07.pdf), [Allen & Trask](https://research-information.bris.ac.uk/en/publications/an-experimental-demonstration-of-effective-curved-layer-fused-fil/), [Huang & Singamneni](https://www.emerald.com/insight/content/doi/10.1108/RPJ-06-2013-0059/full/html)
- Other — [Optimal discrete slicing](https://hildebrand.bht-berlin.de/3dprinting/ods.pdf), [arXiv 2201.02374](https://arxiv.org/abs/2201.02374), [arXiv 2411.07225](https://arxiv.org/abs/2411.07225), [Bengtsson et al. DESIGN 2024](https://www.cambridge.org/core/journals/proceedings-of-the-design-society/article/design-and-evaluation-of-nonplanar-material-extrusion-on-a-3axis-printer/B68255E26603A692C99FFF47BFE047E8), [MDPI JMMP 8(6):270](https://mdpi.com/2504-4494/8/6/270), [ISAM 2024 non-planar ironing](https://isam2024.exordo.com/files/papers/41/final_draft/ISAM_Paper.pdf)

## Methods — tools you can use today
- OrcaSlicer ZAA — [PR #12736](https://github.com/OrcaSlicer/OrcaSlicer/pull/12736), [issue #5053](https://github.com/OrcaSlicer/OrcaSlicer/issues/5053); Bambu Studio ZAA — [adob/BambuStudio-ZAA](https://github.com/adob/BambuStudio-ZAA), [PR #10141](https://github.com/bambulab/BambuStudio/pull/10141); [Theaninova/GCodeZAA](https://github.com/Theaninova/GCodeZAA)
- Non-planar tops — [fich-l/OrcaSlicer-Nonplanar](https://github.com/fich-l/OrcaSlicer-Nonplanar), [ZimengXiong/PancakeSlicer](https://github.com/ZimengXiong/PancakeSlicer), [discojon/nonplanar-top](https://github.com/discojon/nonplanar-top), [JonasMerrell/OrcaSlicer PR 5](https://github.com/JonasMerrell/OrcaSlicer/pull/5)
- Post-processors — [CNCKitchen/GCodeBending](https://github.com/CNCKitchen/GCodeBending), [TengerTechnologies/Smoothificator](https://github.com/TengerTechnologies/Smoothificator), [Bricklayers](https://github.com/TengerTechnologies/Bricklayers), [NonPlanarInfill](https://github.com/TengerTechnologies/NonPlanarInfill), [etinaude/Non-planar-ironing](https://github.com/etinaude/Non-planar-ironing)
- Historic Slic3r forks — [Zip-o-mat/Slic3r nonplanar](https://github.com/Zip-o-mat/Slic3r/tree/nonplanar), [DrEricEbert](https://github.com/DrEricEbert/Slic3r_NonPlanar_Slicing), [teachingtechYT/PrusaSlicer](https://github.com/teachingtechYT/PrusaSlicer)
- Direct toolpaths — [fullcontrol.xyz](https://fullcontrol.xyz/), [FullControlXYZ/fullcontrol](https://github.com/FullControlXYZ/fullcontrol) (Bambu device: `fullcontrol/devices/community/singletool/bambulab_x1.py`), [CodePen cube-merge tool](https://codepen.io/Boaztheostrich/full/JoKygVL)
- Overview — [3D-Printing-Discord wiki: Non-Planar Printing](https://github.com/3D-Printing-Discord/wiki/wiki/Non-Planar-Printing)

## Bambu Lab P1S — profiles, format, connectivity
- Bambu Studio source & profiles — [bambulab/BambuStudio](https://github.com/bambulab/BambuStudio) (`src/libslic3r/PrintConfig.cpp`, `Print.hpp`, `Format/bbs_3mf.cpp`, `resources/profiles/BBL/`)
- OrcaSlicer — [OrcaSlicer/OrcaSlicer](https://github.com/OrcaSlicer/OrcaSlicer)
- G-code / protocol notes — [Doridian/OpenBambuAPI gcode.md](https://raw.githubusercontent.com/Doridian/OpenBambuAPI/main/gcode.md)
- `.gcode.3mf` format — [estampo/bambox docs](https://raw.githubusercontent.com/estampo/bambox/main/docs/gcode-3mf-format.md), [bambox on PyPI](https://pypi.org/project/bambox/)
- LAN printing — [BambuTools/bambulabs_api](https://raw.githubusercontent.com/BambuTools/bambulabs_api/main/examples/print/print_gcode.py), [DMontgomery40/bambu-printer-mcp](https://raw.githubusercontent.com/DMontgomery40/bambu-printer-mcp/main/src/printers/bambu.ts), [bambuuzle](https://pypi.org/project/bambuuzle/)
- Headless slicing in Docker — [maziggy/bambuddy slicer-api](https://raw.githubusercontent.com/maziggy/bambuddy/main/slicer-api/README.md)
- FullControl on Bambu — [forum thread](https://forum.bambulab.com/t/anyone-have-success-working-with-fullcontrol-gcode/5726), [MakerWorld A1 mini spacer](https://makerworld.com/en/models/2294459-fullcontrol-nonplanar-spacer-for-a1-mini)

## Community / press
- [r/BambuLab: Nonplanar slicing integrated into Orca Slicer](https://www.reddit.com/r/BambuLab/comments/1xgvw6e/nonplanar_slicing_integrated_into_orca_slicer/), [Bambu forum: anti-aliasing for FDM](https://forum.bambulab.com/t/anti-aliasing-for-fdm-3d-printing-is-finally-here/232671)
- [3dbite: PancakeSlicer explainer](https://3dbite.com/non-planar-3d-printing-explained-pancakeslicer/), [lemondedu3d: Bambu non-planar](https://www.lemondedu3d.com/en/non-planar-3d-printing-bambu-lab), [Tom's Hardware on PancakeSlicer](https://www.tomshardware.com/3d-printing/3d-printing-developer-creates-self-hostable-non-planar-printing-slicer-pancakeslicer-makes-non-planar-3d-printing-accessible-potentially-leading-to-rapid-community-development)
- Hackaday — [non-planar infill 2025](https://hackaday.com/2025/04/23/improved-and-open-source-non-planar-infill-for-fdm/), [non-planar ironing 2025](https://hackaday.com/2025/09/17/smooth-non-planar-3d-ironing/), [2024](https://hackaday.com/2024/09/15/non-planar-ironing-makes-smooth-prints)
- Test models — [Printables 848822](https://www.printables.com/model/848822-non-planar-3d-printing-test-models), [Printables 1892634](https://www.printables.com/model/1892634-nonplanar-test-print)
