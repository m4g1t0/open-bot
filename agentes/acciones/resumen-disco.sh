#!/bin/bash
# Ejemplo inofensivo: las 12 carpetas más pesadas de tus proyectos y de los modelos de LM Studio.
du -sh "${PROJECTS_DIR:-$(cd "$(dirname "$0")/../../.." && pwd)}"/* ~/.lmstudio/models/* 2>/dev/null | sort -rh | head -12
