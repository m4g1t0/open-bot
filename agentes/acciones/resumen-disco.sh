#!/bin/bash
# Ejemplo inofensivo: las 12 carpetas más pesadas de ~/IA y de los modelos de LM Studio.
du -sh ~/IA/* ~/.lmstudio/models/* 2>/dev/null | sort -rh | head -12
