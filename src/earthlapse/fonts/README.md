`Inter.ttf` is [Inter](https://rsms.me/inter/) 4.001 by The Inter Project Authors, under the [SIL Open Font License 1.1](OFL.txt).

It draws the place names that Pillow's built-in font has no letters for, such as São Paulo. To keep it small it has one weight and only Latin, Greek and Cyrillic letters. It was made from `Inter[opsz,wght].ttf` in [google/fonts](https://github.com/google/fonts/tree/main/ofl/inter):

```sh
uvx --from fonttools fonttools varLib.instancer "Inter[opsz,wght].ttf" wght=400 opsz=20 -o regular.ttf
uvx --from fonttools pyftsubset regular.ttf --output-file=Inter.ttf --no-hinting --notdef-outline \
  --layout-features=ccmp,locl,mark,mkmk,kern \
  --unicodes=20-7E,A0-52F,1E00-1EFF,2010-2027,2030-203A,20A0-20BF,2116,2122
```
