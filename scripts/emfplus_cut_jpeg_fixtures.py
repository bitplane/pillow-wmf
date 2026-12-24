"""EMF+ sheets of JPEG files that are cut short or damaged, alone and as strips of TIFF.

The photographs are ``photograph`` of emfplus_image_fixtures.py in 96x80 pixels and fixed, since an encoder's version
can change them; Pillow made them with quality 75. The other files have the drawing of emfplus_old_jpeg_fixtures.py,
some of them larger than a decoder is likely to read at once.
"""

from base64 import b85decode

from emfplus_image_fixtures import Sheet
from emfplus_jpeg_sampling_fixtures import (
    ALL,
    ALONE,
    FULL,
    GREY_ALONE,
    HALVES,
    jpeg,
)
from emfplus_refused_tiff_fixtures import (
    HEIGHT_TAG,
    JPEG,
    ROWS_PER_STRIP,
    SHORT,
    TILE_LENGTH,
    TILE_WIDTH,
    WIDTH_TAG,
    YCBCR,
    marked_sheet,
    page,
    tiff,
)

from pillow_wmf.emfplus.constants import InterpolationMode as Mode
from pillow_wmf.emfplus.drawing import FillRects
from pillow_wmf.emfplus.images import Bitmap

FIXED = {
    "grey": (
        "|JeWF01!$>Nk#wx0RR9200961|JwjV00;&K2L=TQ2L}fU2?z=d6b%du3k(?&6Au&}8Xq1V8XO!TBrYc)A}k{u94I#_EHE)NG&CP4IXyTsJT5"
        "adGXKB;3kU#E0AK+D5di<h03QGV0R;g80RaI400000000000RjUA1qKHQ2?`7U!~nGr00IF60|EpC1qB2I0004f0RjU61Q7)iAu&M)6H#FYB"
        "5@QlfsvsIBSNvk6;jdgBr{@if(Z&17Z@2DB_<~*DJnEIHa9pqIzvQ7Mn_0VN>fx-"
        "R##YAT4Q8oW@l(=YIAgTc6WGrdV_?8hKGoWijtF*m6n&7nVO=bq@|{(sHv*5v$VCgx45~w!o$SH#>dFX%F@%+)z;V8+1laa<K*S$=jiF`@$&"
        "QZ_4fDp`TGCb00;pA002J#@#MD)+NKBvDWt(P^@OqMR-"
        "&~hwO)$P+O9`#7qv_f3R6jfY3mVc<c%f?sTLB(ti@<gYQF`R;sz@Gc4(uLN%pBkDmqdy+fBhV^@y?QR${d$wO)$P+PwK;E!wQbXisXr6`!?S"
        "j@%B_WfUmlokbxT9MzbuN$po+v-"
        "Yd8+X3392o|^~to^FwcHnlY!Ud(J?L`z<Ngc2qs&If(^rY)tpg<{2CJCpkMXB#>>YKpG9cmgYOG~k7Wm|_BjZQ{?h}Pkx<kOZS$E8`0)SlJE"
        ";F@~GSoEtgT9ewZMQ80-"
        "BenyzB${okjk)3k`w}zxQZAcjj2J)(9;A`^8nc3F>k(?P6{$U{^j3b=aywu<SDr;`PingrpS4|%*bdb=Kq%=+$)~JEs?2tz_N%t`if!&LnUX"
        "78a-"
        "vI_oJR;G;{ry)u?OWK6NACQ;;fj3wXMAKMKo=3yUDkBSX@iA;kLt%FypDh@Hy$tUR!4V)c(vx^KS?G$l^QvpO<j+3gkzT({UTSW}=FCCAFUI"
        "Cxlr+w|(Qtt8RB34YHCE`QYs*2ZMvfauM4B+NTHwEhi?Nu@<W_+LPL@#b@nTW3~geN`gr>1rYhtU&02@BW2y>N>`1${{YeK)UQq1GN)WPsG^"
        "cJwVv(?VOv+*_KTZ)_ln){aK3h>C+}v#;e4U;AKkwcOB`!!1*Gvpwy(SF_SY5<6}#Z&yqz{b-"
        "pzx{d8gz*yiO{A^oey(`FxX9hyJ+T>Jeps@D|T2_48NJ#d6e~nsUTg^s6!2liIGuXYE&Gwga_TSi;ius@E!}7_IJ+4ZMZS5MA4rhC`gWipDS"
        "AT^#c5ApjrVr^;$y^oey(`FxX9hyJ+T>Jeps@D|T2_48NJ#X%I2t*rNOOA6Y)-?UuY-@I1ugN5_8DL;EQ4-"
        "4fFkpAuXqFCcwSS=@t6}5feXSTSoc&*<DE#&F3{`PDhTg^Wq{o-+0D-"
        "mk39jQI4^j3b=aywu<RfUW#F9MUTIbtnU30Nb$o;OIX%K>#fcLvT9LBflR=KbT4cvXaAGnkv@#WGmqTUae8iWRke-"
        ")FYCuz0QC2QB33vHtdK9$U>nA^qZUQ~v;@OR9g%<eH>E^~Uc|i!1*CfVO#GubRG&DhQ;FZD+fJSXR~c{i5dH{o=QL950=zN&DHbcwZ=dhxc#"
        "AfB)G"
    ),
    "grey-progressive": (
        "|JeWF01!$>Nk#wx0RR9200961|JwjV00;&K2L=TQ2L}fU2?z=d6b%du3k(?&6Au&}8Xq1V8XO!TBrYc)A}k{u94I#_EHE)NG&CP4IXyTsJT5"
        "adGXKH=3kU#E0AK+D5di<h02%-Q0|5a60RR9100000000000RsXB1P1@w00;pA00001`0cf--"
        "rEPsTCM#W6RrMwx3w5j_TL8EU>zz4C9OOjpK$5K)h}UH()Ri5UtsHM-yDs!>uc*K`DxbIp*>*mQud%Yt>gd103Z+m0{{X80RRI5000000000"
        "00Rj*a0}>!26Cp7p|Jncu0RaF31p@2iLXkkH#<QVFpipZ%6p9TBMFO8HMFN~C6#G-}M_lnn-ZUx3g(87S_~oCDF`-"
        "DHQYjP)d}vZk{Ohds{{U3el|D2n6bet<<V|&Hb^3g`(4<f)HH!XyK2+CMmt6`)0+U(M{7o*uPn9*-"
        "|HJ?(5C8%I1O)>G0|5X400000009C3195>75+N}{Fu}qiK~a$tGEjp5+5iXv0RRR+0{*^lZkExvS({~D*yujtNd#uuaP=E+ACGtU1KPh3TM>"
        "|R$J6)G(-Pz3)Z@iF!C*#SOs|68Vbt1?6oHqDvS7BBH8-"
        "qtGesI;@lO2^t@@pVE{2FTYt}iLqKz<kr+6#~%gL4STg*C}QUZ`N@m5S0(#EFs=&>3vA{!w808hWx+dxtVUMk6g+E~=yvCPdBX@kW(!C*#SO"
        "s|68Vbt1@|HJ?!5C8%I1q1>E0RR9100000009vI5Fs&9AVFb~vGH+%q0#@^00;pA00BQC2?}B6h=nlI4<*n63kH%6G!LNw7PJzWC9G3Z4FrI"
        "5C<@QnhMF5f1(|>ma)#D|3Sp#$k`ib2P~s|DXB`W#<p8LUkXr2Wyax2vKq|$D>Oz=p2m~>@L|ZxwHgf<EO)(}q&dZ<y>9!=#dD&!o1D-"
        "CN%r=AqNCJ^ky_>Y3f|2MBc)D`{4^1&9I?l_W0qM3R&w1Ho2GD>>hKd^ob&G1?b1481O|d3>&dVdv9PxDK03MoROm&@?NB`OY2mt{A000osR"
        "-}%y`mdX>T9v73KuZ6_03i?o00IL6009L7000000000101+WEL17S4agm|nAphC`2mt{A0Y4BfAV|tsi&36WC>%hMl(Auyu@rZb@Kg&bzCbk"
        "uQpH+~@_9t!JIUn$<ROogvoW4eC?_Ce$^pn9hd;oafhMNlNXl5TU6vd925Bt5qcX)>i1Jd!T8#2}K{+T5d{X}a5D+STRX+@+iwyF4K{*-"
        "Z@`7>%nwet4Jc>bpP*$j+2OwH-(}<i(0$QvKR@%VMvoxC7`bDf*)sLd#?`Kf87N&eQX~Rw+oPj<v#e{i0pqzvX5x-"
        "b<8f5RIH4hT&TnWWF@tTK;b-o1V-1yJx1^th^$oyrBwGrg<f^r0EF-;rDyLqMMfIZXtfq!G}@-"
        "tBJF15g%Q=b{Ac$Zt?PHoSOSVxn}3CIzGZY(Od0YpZILO2C0)S8Ehb-o1V-1yJx1^th^$jw8<y4M16PJCzo*#"
    ),
    "colour": (
        "|JeWF01!$>Nk#wx0RR9200961|JwjV00;&K2L=TQ2L}fU2?z=d6b%du3k(?&6Au&}8Xq1V8XO!TBrYc)A}k{u94I#_EHE)NG&CP4IXyTsJT5"
        "adGXL8ELjeg12@DGi7!3^=G9erxGBPqUGBPqUGBPqUGBPqUGBPqUGBPqUGBPqUGBPqUGBPqUGBPqUGBPqUGBPqUGBW?b01*fPPyk>90U`hb5"
        "di}c0sq7R9{>OW1pxs80RaI300000000010s{mE1_uZU3Jd?l0JRVR0s#X90t5pE1q1{D00Dgg0s{a95d{(<F+m0sQDFxnaTGFvk)a49Lb1U"
        "WQqk}vGh%Xr2?`b$7#SKRCMPH<Dl|1VH#j*uLqtVJM@UIZQ&d$}S6EqEV`OD!XJ~0^b98lfcX)YvgM@{Khlq)al9QB`mY0~BnxdnmrKYE-sj"
        "9NGw6(UkxVgH*!^FkL$H>Xb($mz{*4NnC+Tr5k<mKk)=;`Y5^7Hid_V@Vt`v1fL9{~UZ0RaI40RaI40RR91000010s{mE1_uZU3Jd?l0JRYS"
        "0s#U91Oo&I1q1{D0Rndb0RjUN1O*{61`<J02Vrp&A~Jyp6he`qvB3!=Gg9ysVsg<679=#`CGi&+85$-hC@Cs6Ha9pqIzvQ7Mn_0VN>fx-"
        "R##YAT4Q8oW@l(=YIAgTc6WGrdV+(5g@%WSiHeewl$Dm3n3<ZQqok##r>Lo_va__cwzs&sy28W6#m2|T$;#5x)YaD4*xB0R<K*S$=jiF`^7H"
        "id_V@Vt`v2Mh3<CiG0ucid06zfn<hKjjrU(T*(qNkVyjF8Yg5{=iP?LLzX)sMpu$DDuD?)o$&DO`_F;cWoUX4W(n!;H0t5I5$+O%M@+(5-"
        "&j?ENuNj}xjI8ehh@lw_F-Ja$SoqR&QC8u*XD?e(v9k^cAY(k@@BMr6b;j=uwNB3`4-"
        "B|9G3iP#_(2O7yrk4cM)*{EHdHBrwQuk>cv>$RT6Hi!+Rk*E5?N_3+_OC89aX6`7N2^M@iRa4+Zq;ThLVH$(R({oTJ8(N!y@$%BKYF3~T|7@"
        ">j8=ZtayxK4Rgi&cYtfZVHWDX&D$YV8g&b3;?L~fniLENtrBYkAez}9E8hCg{J6Q!G8648lSRE3Il4+JAwI{V*iqG1w$7}~`oFEnTbTaBxS2"
        "aWBY2sVhtsSr(s$hX?PL!Q%JWg*%4!K}@bR^#AC=d!$OM+?Z5o6MxGd`5P+GpYvA95@cPgsjpxUEU;SE94_uPQWgIH_Jot4g|wlJ?H2ybOWX"
        "p{}AkU^`MtrrOBco*+-"
        "LBR`dNRmt3A%%qp8_PI|Jsx*}xL|aQ{x3_CQ^Eryr((GDUR^i4YQ<0zIHK@96nlNDiBzlrZ<Z8|duR8Rw)8?rp+USo<6T}g(4oVSf{a@*8{o"
        ")!<O-"
        "ivAs}Wk0+PSOdSd3G&P8u^&DlA2hO0ylQJ*z@1KWe!hupO&RK36)AnxW{^#HF$4ky?}5uEl5VSL3z=wN4NU`YIW9Dl3|y_+30pdljR$1GP>N"
        "3VkOgv&81~aO;)_r9w^aH>D>grC5tqnC(gJUpHSe#A2PIdlY7(R9K5unC(gJSK_nwtFhYw+OH3l&ZFk2dNlDVY*4qfQ*Uu}%#m8#l@eUc;y6"
        "Jk7!o!Wh(9R+oE{Dj6=cLMt!?L;DWhwR-"
        "c7s0!s1=04YnM4haFBAfzM8A+6g4o6hr4pe+U~qjhA<kDPA`3{{Tm`QoT21%AIiHqKZh?)_b@mg>7GN+AeMH-Ya*(!ui^ipS_z0h4P2Ue|G#"
        "=yGIL3m%_iV>u<Q}Sec^2+c);7_F^xact6%h5#QweyN8%pB0P?ph~3*Y6jQ-"
        "1toLa=BFYWB?;b^4bGYDbl#q|l2WdDw93Cl>#~RwfX*^J^tM2<fwZ((QZumKGCryv{vtaVxY55QD6N;bxB3)DdUnJEb{{XHxdW2bD`~|bh{e"
        "0E*aaz=;&aKSXr}h5;3~da;taeNK`TqdJoV6z=rC5tqi0w)3Uol@Y#A2PIeoaPdB}Is_=~iR4C$(rrXYE%bwga_ZA1j?l%~15I;%%`)D?e(x"
        "9k3m$(#95-"
        "fnJ^P*huPkQmrWrSi;iurRz>ui&u+`&ztvY9=!+Lr*f)cir(oE+sItO1>L!5WI4;2tYZD;(a$c@5CQ$_e5R%U07#cq{{WZCHAsK!jozUaSN{"
        "M3Z1TTfHGLdZWULY0&l{vx<$$`LJA-ElAmK&D^M3KjJSxI58O%-c;+ZUQt*jQ4#R}TK@3Y%nSUgtmgO>7i*#7`~HV-Z4pOF6XIIpXs+ou-"
        "$e_!xdUD4_wib&Shd$=WqZC`KNE^Y7LD|f-d`P!79y_*Mx@`uQOcKlH+ajmQtlf??!zVEZ!Tv$9-"
        "?}L`|blCp@do~X(=AV%M@i?jf0MaGZKjrdGQXl%`cc?{`{{X;SJg?WyUq=-LQbxA3-N7s?YWsfCb8mj}TfPn#&eWv+?ASanls-"
        "fIx8k(^zpv5t*@6Gr"
    ),
    "colour-progressive": (
        "|JeWF01!$>Nk#wx0RR9200961|JwjV00;&K2L=TQ2L}fU2?z=d6b%du3k(?&6Au&}8Xq1V8XO!TBrYc)A}k{u94I#_EHE)NG&CP4IXyTsJT5"
        "adGXL8ELjeg12@DGi7!3^=G9erxGBPqUGBPqUGBPqUGBPqUGBPqUGBPqUGBPqUGBPqUGBPqUGBPqUGBPqUGBPqUGBW?d01*fPPyk>90U`hb5"
        "di}c0sq7R8UO$S0|5a5000000000000065009IA2LHqW8UX<S0|5a60000000000000C60|f>E0sq<n3<CiG0uTcb0005;##Osaqi$;w-"
        "5M))XErMFmuI+b&no=$bUFMg9Lq)Za&!H3l0wEk?A6Lql#01G3-1mD*O7SxsVv&%>D1Gvp)#rz%?^@$^Ryn13bQJTY7=u<mc8;ucC=k<0*-"
        "U#(X%g-"
        "OLRI(&i2ILQtV7g4Qnbx348y<03Z+m0{{X80RRI500000000000Rj*a0}>!26Cp7p|Jncu0RaF31p@2iLXkkH#<QVFpipZ%6p9TBMFO8HMFN"
        "~C6#G-}M_lnn-ZUx3g(87S_~oCDF`-DHQYjP)d}vZk{Ohds{{U3el|D2n6bet<<V|&Hb^3g`(4<f)HH!XyK2+CMmt6`)0+U(M{7o*uPn9*-"
        "|HJ?v5dZ@L0RRF50{{R300000000330}%uT5E2tHGXL5D2mu2D0Y3qTMR3M%PvmiP`yiX)Ium^{l{ut_x=w^L3BDdDv-"
        "(fdL}~05u0kR3oe9u}L*Y6fk&DQrL*Y6TZISc;!~h`?00II60s;d800000000000s{a61R)VI5F#ToK{Nl_00;pB0RcY&ZeRw68`#^_x&{9L"
        "TZ_rZ<JLPq??WgU+uU9)-pW}mRTy?>Wqt!3LuDD33)M$w-"
        "RNZl8+(O^#dFN{UGi5CC5`GY7RzM=97AOpmJ8KG$zytp#j@EzP>)cDpV)aUZ&7%*TPg9XqqF}21_#!>fB(b)DG&ex00adC1Oov8000000003"
        "300VJ>5fULWLNLL?B0*7+6EaYO|Jncu0RaF8KLY-~Z*G>+w^^HIUD)V8;YkE$*>Lq6Zy%3$_XFC$5L*$DbH~&7(bE#+<J9BDJHcQ^UQDlo-e"
        "J_*kQ9NJin3s~mNhr5b2CL6VDV1<5Uu*1gD!@MHEY&6nWBv_c&B(Q2+PTp@LS9}n^FRhGVxYS7ShJ1_2{u0FCrTt{{T<F*4sc*23{)3g4$Tr"
        "-m%Qh6lsISJHcQ^UQDlo-eJ_*k^jU1BoF`s00jgB0|5X4000000003I01zQDQ6NEKk+Jb{fuYg=+5iXv0RRC%Aqfg$=7@zb(+?%k0Sg9_4Kx"
        "p-02Z_om?f-JQw;=wb0`YW*@l`MLIs(C5psssf(l`zg_06y^-"
        "$s}T4x;#ujK%!kC0mI^1KH0)<7!7hw4I@Z3qN0x<p$#3pR5A4^1&9I?l_W0qM3R&w1HodIO#=oXj?a0!RXpQoWnBpMsI-"
        "4tTnA01r(uCOXc`paJQ&B+q%-WCqZHNrs9W26c;S;BzSe4^6Qqd(O)v&>Zn}<^Ud=VoY_Nmq-8F01N{G00IC50000G-"
        "J*z92n+t&`ljyrz2%mwnv_l%(qNDO!~h`?0RaF40RjgA00000000000RRy(Q4k?Pfsw({@bUlJ00;pC0RcY{XK+BWdvkYl+I+`2W|{=S07h3"
        "+JD)MZ6d|PEIK%U1c+ZRNjQYa_)UKv?3=>dxs6P4r!!YZlK4Yi<!~h`?0RRF41OfvA00000000000RRy(5FtVEQE`#M;qm|400;pB0RcY{78"
        "HnlcOEjsZf<!iKx~?nHeeS+pk{~`NNNE0F1S;IF;J8afstaNC}7?0J|!Bl>%YjwLQuW*Mk!J8-"
        "_x9vz502>KmWu4ArJuo0s{d60R;g700000000315g{=_VGvPqk)h!r|Jncu0RaF3KM*b;NXl4?QJzmI96*tjv0;?46nB#FR0}G;Ks5wX#afK"
        "=c|_tn$>jj#A&-=^F`iE-Cm>_W0mvVRKfs)UCZ^y>%2=^omK*s7X)L~@GR0bm@>0cGjPiLwIVcT$QvU!D5Gs9DKMbXd4DxwFIT_^gf^r0!nP"
        "S2`ia~%-R;Zx|AX;$Kh@46STC59J+Q81UG@9A^MXXrWkD}r4XHc~krhGPO!%iTafj%<Dgn2xmoP-JyzgTq|WbdOj4-"
        ")HK3B@__num#Xz69pn_|NJE{g1oI{AG%@5#;iMas+BIO&iF&d8OrmJ=6Mue`D_QGf?p^wZNQHpBbolms{XYZO@EYN0Z74$Pt2WEGoAFL`H@}"
        "I0Y-znum#Xz69pn_|NJE{g1oI%|pbx*8*`)d}sgJ"
    ),
}
PHOTOS = {name: b85decode(text) for name, text in FIXED.items()}
PIECE, LARGE, STRIPS = (24, 20), (400, 240), (24, 24)


def sheet_of(files, size):
    """Of each file the piece of this ``size`` from its place on, and a green bar that shows playback went on."""
    sheet = Sheet()
    sheet.mode(Mode.NEAREST_NEIGHBOR)
    (width, height), step = size, size[1] + 1
    for index, (data, place) in enumerate(files):
        x, y = index % 5 * (width + 1) + 1, index // 5 * step + 1
        sheet.image(sheet.define(Bitmap.from_file(data)), (*place, *size), (x, y, *size))
        bar = x + width, y + 2, 1, height - 4
        sheet.writer.add(FillRects(0xFF00FF00, [bar], compressed=True, color_brush=True))
    return sheet.finished()


def scans(data):
    """Where the header of each scan begins, and where its data begins and ends."""
    found, at = [], 0
    while (at := data.find(b"\xff\xda", at)) >= 0:
        start = end = at + 2 + int.from_bytes(data[at + 2 : at + 4])
        while data[end] != 0xFF or data[end + 1] in (0, *range(0xD0, 0xD8)):
            end += 1
        found.append((at, start, end))
        at = end
    return found


def cut(data, scan=0, part=0.5):
    """The file up to such a part of the data of a scan."""
    _, start, end = scans(data)[scan]
    return data[: start + int((end - start) * part)]


def changed(data, at, value):
    return data[:at] + bytes((value,)) + data[at + 1 :]


def cut_files():
    """With the place in the picture where the data ends."""
    places = (0, 14), (36, 38), (52, 54), (60, 46), (72, 14), (68, 38)
    for scan, place in enumerate(places):
        yield cut(PHOTOS["grey-progressive"], scan), place
    places = (0, 0), (36, 38), (19, 21), (20, 21), (52, 54), (60, 46), (72, 14), (19, 21), (67, 21), (68, 38)
    for scan, place in enumerate(places):
        yield cut(PHOTOS["colour-progressive"], scan), place
    yield cut(PHOTOS["grey"]), (44, 46)
    yield cut(PHOTOS["colour"]), (51, 37)
    yield PHOTOS["colour"][:-12], (72, 60)
    yield cut(jpeg(FULL, size=LARGE)), (0, 110)
    yield cut(jpeg(HALVES, size=LARGE), 0, 0.97), (195, 213)
    yield cut(jpeg(((1, 1),), GREY_ALONE, LARGE)), (0, 110)
    yield cut(jpeg(HALVES, size=LARGE, restart=25)), (179, 101)
    progressive, alone = jpeg(HALVES, size=LARGE, refined=ALL), jpeg(HALVES, ALONE, LARGE)
    yield cut(progressive), (158, 69)
    yield cut(progressive, 1), (0, 110)
    yield cut(alone, 1), (185, 101)
    yield cut(alone, 0, 1), (185, 101)


def damaged_files():
    """One byte is another, most of them such that levels go far out of range, or the file ends between two scans."""
    grey, colour = PHOTOS["grey"], PHOTOS["colour"]
    yield changed(grey, 700, 0x11), (44, 46)
    yield changed(grey, 1046, 150), (72, 60)
    yield changed(colour, 1354, 142), (56, 60)
    yield changed(colour, 1087, 249), (72, 60)
    yield changed(colour, 978, 175), (72, 52)
    yield changed(colour, 1882, 207), (72, 60)
    grey, colour = PHOTOS["grey-progressive"], PHOTOS["colour-progressive"]
    yield changed(grey, 396, 189), (24, 40)
    yield changed(colour, 542, 153), (0, 0)
    yield changed(colour, 387, 238), (72, 16)
    yield changed(colour, 809, 173), (24, 44)
    full = jpeg(FULL, size=LARGE)
    yield changed(full, len(full) // 2, 0x11), (0, 110)
    # The table before a scan begins with 2 bytes of marker, 2 of length, 1 of number and 16 of counts.
    for data, table, scan in ((grey, 364, 407), (colour, 366, 400), (colour, 1489, 1524)):
        for end in (table + 1, table + 3, table + 12, table + 21, table + 28, scan + 1, scan + 6):
            if data is grey or end > table + 20:
                yield data[:end], (36, 38)


def strips(*parts, rows=8, entries=()):
    fields = {WIDTH_TAG: (SHORT, [24]), HEIGHT_TAG: (SHORT, [24]), ROWS_PER_STRIP: (SHORT, [rows])}
    return tiff([page(3, 8, YCBCR, compression=JPEG, strips=parts, entries={**fields, **dict(entries)})])


def strip_files():
    whole = jpeg(FULL, size=(24, 8))
    early, unmarked = cut(whole), whole[:-2]
    for part in (early, unmarked):
        yield strips(part, whole, whole)
        yield strips(whole, part, whole)
        yield strips(whole, whole, part)
    yield strips(whole[:-1], whole, whole)
    tile = jpeg(FULL, size=(16, 16))
    tiled = {TILE_WIDTH: (SHORT, [16]), TILE_LENGTH: (SHORT, [16]), ROWS_PER_STRIP: None}
    yield strips(cut(tile), tile, tile, tile, entries=tiled)
    yield strips(tile, tile, tile, cut(tile), entries=tiled)
    yield strips(tile[:-2], tile, tile, tile, entries=tiled)
    header = whole.index(b"\xff\xda")
    for length in (-10, 1, 3, 10, 13, 14):
        yield strips(whole, whole, whole[: header + length])
    alone = jpeg(FULL, size=(24, 24))
    for length in (10, 14):
        yield strips(alone[: alone.index(b"\xff\xda") + length], rows=24)
    later = jpeg(FULL, ALONE, (24, 24))
    yield strips(later[: scans(later)[1][0] + 6], rows=24)
    yield strips(later[: scans(later)[1][0]], rows=24)


def cases():
    yield "emfplus-images-jpeg-cut", sheet_of(cut_files(), PIECE)
    yield "emfplus-images-jpeg-changed", sheet_of(damaged_files(), PIECE)
    yield (
        "emfplus-images-tiff-jpeg-cut",
        marked_sheet(((data, STRIPS) for data in strip_files()), size=STRIPS, step=(25, 25)),
    )
