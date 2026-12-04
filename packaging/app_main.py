"""Entry point of the packaged app (PyInstaller). ``--postprocess`` runs the Bambu Studio hook."""

from anyplanar.app.launcher import main

raise SystemExit(main())
