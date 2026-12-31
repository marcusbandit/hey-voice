_voice() {
    local cur=${COMP_WORDS[COMP_CWORD]}
    local cmds="start stop cancel toggle key stream command undo meeting pad rewrite retype restore status history use drop file option lang languages cycle check phase up down restart logs daemon help"
    local history=${GVOICE_HOME:-$HOME/.local/share/gvoice}/history.json
    if [ "$COMP_CWORD" -eq 1 ]; then
        COMPREPLY=($(compgen -W "$cmds" -- "$cur"))
        return
    fi
    case ${COMP_WORDS[1]} in
        drop) COMPREPLY=($(compgen -W "all $(jq -r '.[].id' "$history" 2>/dev/null)" -- "$cur")) ;;
        use) COMPREPLY=($(compgen -W "$(jq -r '.[].id' "$history" 2>/dev/null)" -- "$cur")) ;;
        option)
            if [ "$COMP_CWORD" -eq 2 ]; then
                COMPREPLY=($(compgen -W "output microphone cleanup" -- "$cur"))
            elif [ "${COMP_WORDS[2]}" = cleanup ]; then
                COMPREPLY=($(compgen -W "none light medium high" -- "$cur"))
            elif [ "${COMP_WORDS[2]}" = output ]; then
                COMPREPLY=($(compgen -W "auto type paste copy" -- "$cur"))
            elif [ "${COMP_WORDS[2]}" = microphone ]; then
                COMPREPLY=($(compgen -W "default $(pactl list short sources 2>/dev/null | cut -f2)" -- "$cur"))
            fi ;;
        key) COMPREPLY=($(compgen -W "stream command" -- "$cur")) ;;
        meeting)
            local share=${GVOICE_HOME:-$HOME/.local/share/gvoice}/meetings
            if [ "$COMP_CWORD" -eq 2 ]; then
                COMPREPLY=($(compgen -W "start stop status list show search ask rename delete summarise recover" -- "$cur"))
            elif [[ $cur == -* ]]; then
                local flags=--json
                case ${COMP_WORDS[2]} in start) flags="--title --mic --sink --json" ;; stop) flags="--wait --json" ;; delete) flags="--yes --json" ;; esac
                COMPREPLY=($(compgen -W "$flags" -- "$cur"))
            elif [[ ${COMP_WORDS[2]} =~ ^(show|rename|delete|summarise)$ ]]; then
                COMPREPLY=($(compgen -W "$(command ls "$share" 2>/dev/null)" -- "$cur"))
            fi ;;
        pad)
            local share=${GVOICE_HOME:-$HOME/.local/share/gvoice}/scratchpad
            if [ "$COMP_CWORD" -eq 2 ]; then
                COMPREPLY=($(compgen -W "list get create update delete search history restore reindex" -- "$cur"))
            elif [[ $cur == -* ]]; then
                COMPREPLY=($(compgen -W "--append --json" -- "$cur"))
            elif [[ ${COMP_WORDS[2]} =~ ^(get|update|delete|history|restore)$ ]]; then
                COMPREPLY=($(compgen -W "$(command ls "$share" 2>/dev/null | sed -n 's/\.md$//p')" -- "$cur"))
            fi ;;
        rewrite)
            local IFS=$'\n'
            COMPREPLY=($(compgen -W "$(jq -r '.[].name' "${GVOICE_CONFIG:-$HOME/.config/gvoice}/rewrites.json" 2>/dev/null || printf 'Polish\nShorter\nBullet points\nPrompt')" -- "$cur"))
            COMPREPLY=("${COMPREPLY[@]// /\\ }") ;;
        lang) COMPREPLY=($(compgen -W "auto $(voice languages 2>/dev/null)" -- "$cur")) ;;
        file) COMPREPLY=($(compgen -f -- "$cur")) ;;
        cancel)
            if [ "$COMP_CWORD" -eq 2 ]; then
                COMPREPLY=($(compgen -W "--from" -- "$cur"))
            elif [ "$COMP_CWORD" -eq 3 ] && [ "${COMP_WORDS[2]}" = --from ]; then
                COMPREPLY=($(compgen -W "escape indicator cli" -- "$cur"))
            fi ;;
    esac
}
complete -F _voice voice
