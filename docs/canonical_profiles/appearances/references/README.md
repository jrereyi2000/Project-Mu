# Team references

One folder per team token used in manifests and output filenames:

```
<team>/jersey.<ext>    # NFL jersey portrait reference (NFL PORTRAIT)
<team>/home.<ext>      # full home uniform (UNIFORM, venue=Home)
<team>/away.<ext>      # full away uniform (UNIFORM, venue=Away)
<team>/college.<ext>   # college clothing reference (CLOTHING SWAP / college portrait)
```

| Token | Team | Files |
|---|---|---|
| `panthers` | Carolina Panthers | jersey, home, away |
| `ulm` | UL Monroe | college, home, away |
| `oregon` | Oregon | college, home, away |
| `osu` | Ohio State | college, home, away |
| `usc` | USC | college, home, away |

All three principals converge on the Panthers, so `panthers/jersey` is the NFL
portrait reference for all of them.
