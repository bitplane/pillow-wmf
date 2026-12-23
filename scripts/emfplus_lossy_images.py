"""Small JPEG and TIFF files for the EMF+ image fixtures, fixed because an encoder's version can change them.

They show ``photograph`` of emfplus_image_fixtures.py in 24x20 pixels, and in
23x19 where the name says odd.
"""

from base64 import b85decode

LOSSY = {
    "jpeg-444": (
        "|JeWF01!$>Nk#wx0RR9200961|JwjV015{O2nPlV2nYxZ3JMDj7!VE(4GtX@77-XDA0;FrA0i<pD>pADDKse|A}~QQG&wsyK0YNb"
        "L`g$DNH;w`JOA4NLjej43l0qq91sv3J18P3J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Ift"
        "01*fP6aW|l0TBQK5di}c0sq7R7ytnQ00RI30000000000000F80t5#C!~h}?009F80s;d700000000000RjUA00j{t5)&d}1|&iM"
        "!~huq00IL60000000000000000|o*G2L%7b04EUu0Rsa91qA^B000000000100IO95g`RZ5;0+s(IO)<vElIl+5ij#0RRFK0}%i}"
        "0OBKBK*x<gU91a=JgcOehTC9kbg3s_uFCFXS~x+r_s3t(>q3bEj-c1^8;}ollQ4Z$Wop23DA8*xvj^1<R;&jiv52*n+g6s=u0_0>"
        "R*^BTac~(<ku`ZOrYVQuV{g8G6A^6dc48tnp4Zfnr6IBx)(UwJ!ZhAS$1G>_G&34yRtkZ*Jx7&eLVY$H60l*0^{TI{RpjKXk~7Ly"
        "EM|^8Xf4UgVUJPDS675jflR%vmZXT%7TZuBPt_QbTP01W9fertO3JXUj8p6}aZQ6Bk)8fG{<g~E{@)Q_|Je"
    ),
    "jpeg-422": (
        "|JeWF01!$>Nk#wx0RR9200961|JwjV015{O2nPlV2nYxZ3JMDj7!VE(4GtX@77-XDA0;FrA0i<pD>pADDKse|A}~QQG&wsyK0YNb"
        "L`g$DNH;w`JOA4NLjej43l0qq91sv3J18P3J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Ift"
        "01*fP6aW|l0U-ba5di}c0sq7R82|tS00RI30000000000000031p)*H|HJ?y5C8!L0R#dA0000000000009630|XHT5)&aJVFn~Y"
        "|HJ?m0RaI400000000000000000jmI|HJ?%5dZ-L1ONjG0000000000009630|W&TArd1o1`{GOL1D4c@c-HX3<CiG0ucid06zfY"
        "D`_BO#Zr!(ae>!rqUmsT6C2%tNj|Ag&$Lw+Wb_J@G<_ifQ+DPZs`_cUVLlo@mfTuQZ+7DzN<Qmx5*#e5%U>)9F}oSku~$cYw;574"
        "^3LXmIgyb5Fk85C5!87djo8oTP=kFXTfAI7eaG6dg5wief__#IK_6WzwQEFi;*Wca-?f)pq;`_ES%pu5T-M(VRz+(Mjw%y3>Wo=2"
        "lIYuxLhNrP<=A&)2wE*9Tygn`#<YKJQoZ~*&^llL*#"
    ),
    "jpeg-420": (
        "|JeWF01!$>Nk#wx0RR9200961|JwjV015{O2nPlV2nYxZ3JMDj7!VE(4GtX@77-XDA0;FrA0i<pD>pADDKse|A}~QQG&wsyK0YNb"
        "L`g$DNH;w`JOA4NLjej43l0qq91sv3J18P3J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Ift"
        "01*fP6aW|l0U`hb5di}c0sq7R82|wR00RL40000000000000050s{sF|HJ?y5C8!L0R#dA0000000000009630|XHT5)&aJVFn~Y"
        "|HJ?n0RaI40RR91000000000000spC2mizXBM|@r0|NpF0000000000000310tEvRAp{Z=F*0$1k+J{U01N{G00I#M5dc2`;wxz&"
        "W5rUAoN<BIYRoi!FI-woZ+7DzN~0?^v<A?A+bx2Upwf8a_`;hFA4s~Yx;y2#%8|F0cQiT7jEC`p-NTTMqsZ)T#(y%34QX9#-MBQ{"
        "u}n1bbi*uMJ**&tKDt$E)`;W95gB<U`CM{1oGn_c!l%HlYj1`tBDIId6$zX5Ml6`gbZy5Wb~lpp>^rf9L{I2+4<7<hc?JL3"
    ),
    "jpeg-420-odd": (
        "|JeWF01!$>Nk#wx0RR9200961|JwjV015{O2nPlV2nYxZ3JMDj7!VE(4GtX@77-XDA0;FrA0i<pD>pADDKse|A}~QQG&wsyK0YNb"
        "L`g$DNH;w`JOA4NLjej43l0qq91sv3J18P3J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Ift"
        "01*fP695+j0U`hb5di}c0sq7R7ytnQ0RaI30000000000000051O@~D!~iA`009F70|NyC00000000000RRF61O*WiAtDnLF$N<t"
        "K~ZA=!~hoo0RaI40000000000000001_c8L|HJ?w5di=K0s;XA0000000000009630|gNwVG}Vyk+J{U01N{G00I#M5dc2`;;C%_"
        "V~V8(3j@Od-CKr(`CFj2H&AelXZH%0$9iMn#cnwF^E1=zv4iRysn>={hJ$Yix~T0FH`x$6TJiItiOqbmeT{Ahrp%5*Q^rS(osmV$"
        "u-ID4RgAFh@m7G^dBGbt;uUIGnYR##h~-xO&OfbQrkhnIHGitF)>@i)ooluB{jCdF83THZE`F%nhQE;1H3NgV!XhV`ERRpY_(jzO"
        "`=9^W"
    ),
    "jpeg-grey": (
        "|JeWF01!$>Nk#wx0RR9200961|JwjV015{O2nPlV2nYxZ3JMDj7!VE(4GtX@77-XDA0;FrA0i<pD>pADDKse|A}~QQG&wsyK0YNb"
        "L`g$DNH;w`JO97{3kU!d02l!Q5di<h02lxP0RRI40000000000000050|EpF|HJ?y5C8!K1OfsB0000000000009C61ONpQArccJ"
        "VFn~Y|Jncu0RaF2KLFw*T0qB*B-}RJ16!n-gX*r#A62&1rM0V(Zzh<FXIrxo5w!Ncq=hLBkiM`}$aWE?@-{hRKbfo;VZCaViy5Pj"
        "8kN=I6W~)XYh|e-G=;X*2b1+iB$mljX~$t!Ig+xhD`OS^*#"
    ),
    "jpeg-progressive": (
        "|JeWF01!$>Nk#wx0RR9200961|JwjV015{O2nPlV2nYxZ3JMDj7!VE(4GtX@77-XDA0;FrA0i<pD>pADDKse|A}~QQG&wsyK0YNb"
        "L`g$DNH;w`JOA4NLjej43l0qq91sv3J18P3J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Bi&J3Ifv"
        "01*fP6aW|l0U`hb5di}c0sq7R82|wR00RL40000000000000040RjaB|HJ?n0RRI500000000000000000adF0RP$m3<CiG0uTcb"
        "0005u({HI7XH)}>R4k6vP&EI<02&Yg0|5X70000000000000000RjUA5fcB}00;pA009L8oP`Mr1p>(vk9LwKQLFR7|HJ?s5dZ-L"
        "1poj5000000000000aO50s{~cF*5(!00;pC0RcY&1eiB!nK8!D_W#5H8xa5j1pxs70000000000000010t68;10ny~00;pB0RcY&"
        "l{UO$(D_}JZiUg9fB(b)A`k!o1Ox{F0000000000000010ud51GC>0nAR$p<asS!?2mt{A20sGPAqj4MTi!EXGZLXw5)PW0S0Dex"
        "03Q$l0s#UC0000000000000015da}E5FkNOVS(}g+5iXv0RRC%A>qg#QE*@hp^;UO(+#wZmjHdh)q1+m|Jncy0|5X600RI301)5z"
        "fd9k*84&>h0|5a50000000000000315g{>=|Jncu0RsU6KM-lH=0Q~+#^iWU|HJ?r5dZ=L0|5X400000000000003IAu(}*vH#it"
        "2mt~C0Y4Cksfcl-Om^;L=ZOEr02vSf0|5a60000000000000000TCf#LI2tS2mt{A0Y4B@fdb7q91A5f8!?iTg)F737s_VAxD>YX"
        "u^pTh7Tz?W|Je"
    ),
    "tiff-jpeg": (
        "Nl7XI%mDxZ|JeV)01*fP6aW|lQV{@05dcCF0RP$m3<FXCM*u<q06zfpZ4dZs&p+WF{{Un3uHxHGx3oc!1}odNFA3UzWLn&tiHy@i"
        "vT==|u*l;X<37CmRT(Vej#fgPsUX(}s(ee-Y<0VvSS+ngt-R(uHtp;b;GNmP&JS)g-nO(q;j7>9kAJcHR)($O<xoPseD9(E01bMV"
        "{3GA&ew1q7E>#38*Qw}Q?xwbp+6%VwQFf>x5(lPnpYW=3cqYbK%<pOoleqG5Pt!QA15&-UxVw4Q-F(Mw%z5Pc<E3^QHPkDA9f*H2"
        ";HYLufs@JwcMmYGM0p&I_}$wzbv!m@y<0etOF00tMnic(uHn3nBgpBy8SR?UgTdY>)l4k~kD4cqWL>kycB?MsE%SVt2P1YfUp{Dm"
        "!(NH@C_lSc6Hg?s^D#B(nji4d_9#EQR_twJk;dRnZfdtbWcX=&;u&Cu@9ftP99neg{)RDhVl2@v-!YpT$#U3!S8qz>^|^(og0&54"
        ";fmy2T}vER6EFHG#mS78jd8r3ZzaoNxfrizvT<$j_6zeGOd*L<J81{*Mjv4%MmH1pzHI#5j935J3jhEC0{{U4000;O000320{{U4"
        "000yK000630{{a600343000940{{U4000L7000I70{{U400062000pI1ONd5000O8000#M0{{U400093000&N0{{U4000yK000*O"
        "1ONd5006`R000~T0{{U400031003J72LK@f003M900000000O82mlBG|JeWA07C!@2L}iT1_}rW2nz}d3l10%4h;<s9TgT47$YAg"
        "BqARoAtoy~FD5B8DIp>-K`}HrJ3c->B`!osLp(?~Jw7}C!~h=v009L70RaI40RR9100000009C61O)~M2nh-c|HJ^b5C8%J0|NpC"
        "0|f;H1ONa5eE|Xk00a>Q5+N}`1`|<X2O@D4GJ%ny2qQwV!4*=`@FX*0a)Jp878e*98YLztC@Cs5H8wXmIXXi`MMg(RNlH^xRaRG6"
        "Sz2RcWoBn+X=-zHb#`}nd3u9{g@%WSiHeewl$Dm3n3<ZQqok##r>Lo_va__cwzs&sy28W6#m2|T$;#5x)YaD4*xB0Q;^XAy=I7|?"
        ">hbdP^!4`l`1$((*#"
    ),
}
CODED = {  # The same with arithmetic coding, and with a restart marker after each row of blocks.
    "arithmetic": (
        "|JeWF01!$>Nk#wx0RR9200961|JwjV00RO70|EjA0|NsD0|NvF2n7WM1O*BQ2L=cX3JeSj3JVJj4iXRz4iOFu3lJ6%5fc;@6%`B*"
        "7Z?^47!ni}6#v@*LjeN>1O)^I2?YfS6b%av6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6cqo-"
        "01*fP6aW|l0U`hb5di}c0sqVZ3IGrg1pyEd1^?Or3<CiG0ucid06zf#0Nk_XO#zqbzc=+01mdvWr%I24o5B9=lsAmwKT<7aYVsgK"
        "+Rbm=w3gXq=Ng+zp0f7fl4O&uB@K*`6KAXnHcu%@p3=l{ntmdLMw5aQL>5Yt^dj*OzR0iO1c|(hf89{AHw~S4SJ$z<)8P@((Z^V7"
        "w&b3e0-VY;$1Mt-IzB@qyyU03G56Y$4RITtdL7s`TP_y~c-}H78)3%1e=g}8s@1mU!v=yB-qF-jXo1N<8q93x3=IS`CqtWOh*rlW"
        "4!p!)Qe%RV2dcD{mOIS~ny%aYiC}a$jV8~jqWs=<Er@CJAk;Mmcqo}>EruhJFqp))zv?YqGtjn)xx^_1Z1mHN$IXNV-aP7jMQ&J#"
        "|Je"
    ),
    "arithmetic-grey": (
        "|JeWF01!$>Nk#wx0RR9200961|JwjV00RO70|EjA0|NsD0|NvF2n7WM1O*BQ2L=cX3JeSj3JVJj4iXRz4iOFu3lJ6%5fc;@6%`B*"
        "7Z?^47!ni}6#vNp3kU!d02l!Q5di<p00saM5C#9*00;pA002J#{{Y;x<xK&X>AyGi69nS0-KR>Af}6e$lT6ccZW~z5tD0g|w=s!u"
        ")=_PzNS!Xi$C#bTtUA?d2n=enVvYAw+N?!xQQt~7(nNfCOu_Mb)DZ6mVq5slO*0wK_Txb$_wp2@I%dYg^%-yPxZD5_V&3jM+E&S-"
        "q_8TqP-ox%OZi~L(1GzSGaWsFaw#}yj?tCzDd6i_VwwBl{$De||Je"
    ),
    "arithmetic-progressive": (
        "|JeWF01!$>Nk#wx0RR9200961|JwjV00RO70|EjA0|NsD0|NvF2n7WM1O*BQ2L=cX3JeSj3JVJj4iXRz4iOFu3lJ6%5fc;@6%`B*"
        "7Z?^47!ni}6#v@*LjeN>1O)^I2?YfS6b%av6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6cqo;"
        "01*fP6aW|l0U`hb5di}c0sqVZ1^^HN5dYc$3<CiG0uTcb000610J&MJ44d38-(elqRA+oIWeh%`ol0s2hr$p4%m4%s1^?Or2mt{A"
        "0R;jTQ*;Ky?eyCw5$dXB>?N0GSEcr`ni8B6qZa=FTtNTK00a>Q|Jncu0RsU6KLHkT)1WkdLIqcd`oIsTFTHlUZY|1arxwir%m4%t"
        "1^?Or2mt~C0Y3pd5-%eF!1o5bW*hGcgKc$GOsDwd<Z5%Q$)ei=gjzuzegDh=1P}%P+5iXv0RRR+0$yT-)c*jJ_Mr22xD3baqQ|mU"
        "enni}Rdg(8VkDeP>K2-(749$gb^#ffu)VbTdXWp%qImzz00a;P|Jncu0RaF3KOxE7NU8+}uaqqVSHt#|Vnf<<4w0$Wz=#XIm6v+|"
        "+5ij#0RRF30{{R35b05V|I7dc5e5I+00;pC0RcY{*G0c~fa+w1Q~a5Ij>0O~H(QeZ|I7dc5e5I+00;pB0RcY{k~plY2@s-HK*0kA"
        "_GGnf(D8P1Y^)-Q|I7dc5C#9*00;pA00BP`?E44ciL!r*&LcmS67vjgvi61l00D7d=bbRX|Je"
    ),
    "arithmetic-restart": (
        "|JeWF01!$>Nk#wx0RR9200961|JwjV00RO70|EjA0|NsD0|NvF2n7WM1O*BQ2L=cX3JeSj3JVJj4iXRz4iOFu3lJ6%5fc;@6%`B*"
        "7Z?^47!ni}6#v@*LjeN>1O)^I2?YfS6b%av6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6cqo-"
        "01*fP6aW|l0U`hb5di}c0sqVZ3IGrg1pyEd1^?Xu1ONj6+5ij#0RRFK0}%i}0RI5ov*k?zm+8MZ^%Df*u-&IhkAj=Q{_T`EjNw00"
        "EoEx*AVJ#AZ``z&*<|M$n@XOt_TZ9aldUBUjFA&(tO_<yDM_Bv#BiE^B7{bhf)hj*N|N*<@ejVpuiylUyo-O`P_Z`+op)E)vAxsb"
        "5z*1dSZcQ9o|poh$~4C<3Y|JWLnFN8r@1lr+K~-$8=ZO`*fm=&7YTUYGAJ8i#=U<o=^Lumw&uY9(9)pKPMZ2Oqi3w(IQk<rbzn~s"
        "YYy16bAx8Yt{6nhiIY~vuT%`Ig?m4AC>Ng`dSHmr^ADsT{L)vDN!TvuDLN)@DRCrzJxkJHR(431UZgb)`;YO~25pC9?8o2wKsis3"
        ";XL36?3&+NwWgO+H0yQoj2b}y*#"
    ),
    "restart": (
        "|JeWF01!$>Nk#wx0RR9200961|JwjV00RO70|EjA0|NsD0|NvF2n7WM1O*BQ2L=cX3JeSj3JVJj4iXRz4iOFu3lJ6%5fc;@6%`B*"
        "7Z?^47!ni}6#v@*LjeN>1O)^I2?YfS6b%av6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6ciK`6cqo!"
        "01*fP6aW|l0U`hb5di}c0sq7R9{>OW1pxs80RaI300000000010s{mE1_uZU3Jd?l0JRVR0s#X90t5pE1q1{D00Dgg0s{a95d{(<"
        "F+m0sQDFxnaTGFvk)a49Lb1UWQqk}vGh%Xr2?`b$7#SKRCMPH<Dl|1VH#j*uLqtVJM@UIZQ&d$}S6EqEV`OD!XJ~0^b98lfcX)Yv"
        "gM@{Khlq)al9QB`mY0~BnxdnmrKYE-sj9NGw6(UkxVgH*!^FkL$H>Xb($mz{*4NnC+Tr5k<mKk)=;`Y5^7Hid_V@Vt`v1fL9{~UZ"
        "0RaI40RaI40RR91000010s{mE1_uZU3Jd?l0JRYS0s#U91Oo&I1q1{D0Rndb0RjUN1O*{61`<J02Vrp&A~Jyp6he`qvB3!=Gg9ys"
        "Vsg<679=#`CGi&+85$-hC@Cs6Ha9pqIzvQ7Mn_0VN>fx-R##YAT4Q8oW@l(=YIAgTc6WGrdV+(5g@%WSiHeewl$Dm3n3<ZQqok##"
        "r>Lo_va__cwzs&sy28W6#m2|T$;#5x)YaD4*xB0R<K*S$=jiF`^7Hid_V@Vt`v2Vk1ONj6+5ij#0RRFK0}%i}0Qn<8_+*jn{ndAt"
        "J{GmHMEOsdUZ<saJN=63bl-+nmvecqY34nBzZ`gwsMCcUrxEPjUEQs!w%b3useTx7o?Av!d9^oDN;ZwUKKrk~UA8zqE5X_R3M=T3"
        "4}3C~{{X~x`W>u)+B&nulTB@6%XRieczophW2eb!y*_mFwr~Co^jG89?m6OIO=nh>3Y@Q1?#pibAJh3?8sO>SqZ!tUYt0}3(DWS}"
        "NVWMtcV3U-?E=W`%v4cd$~CG^rX$~N>(u^T;R(qo*_j^_ucPqq?4jb1h_@CNdg|#~q_(zR5Y(do0Eq$tt9_P7meM01+MZMU_G^}x"
        "6aMi$vynv<SN0Yjr0L=5s5X_OxA<azLQ81+AOG0"
    ),
}
FILES = {name: b85decode(text) for name, text in LOSSY.items()}
CODED_FILES = {name: b85decode(text) for name, text in CODED.items()}
