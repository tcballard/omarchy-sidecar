export PS1='\[\e[36m\]sidecar \[\e[34m\]❯ \[\e[0m\]'
export HISTFILE=/dev/null
printf '\e[1;35mOmarchy Sidecar\e[0m   \e[90mv0.0.1\e[0m\n\n'
PROMPT_COMMAND='echo "$$ $?" >>"$PROOF"'
