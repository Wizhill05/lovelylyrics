// Ported from ilovelyrics (GPL-3.0), commit ca7535b: package/contents/ui/ChalkDoodles.js. Only the QML module lines changed.

// Small line drawings for the "Chalk" theme, and the words that call for them.
// Same stroke format as the alphabet in ChalkEngine.js ("L" = straight segments,
// "C" = smooth curve), roughly -0.5..0.5 around the center, y pointing down.

function dot(x, y) { return ["L", x, y, x + .015, y + .01]; }
function ring(x, y, rx, ry) {
    const p = ["C"];
    for (let i = -1; i <= 9; i++) {
        const a = i / 8 * 6.2832 - 1.2;
        p.push(x + (rx + .012 * (i % 3)) * Math.cos(a), y + (ry === undefined ? rx : ry) * Math.sin(a));
    }
    return p;
}

const DRAW = {
    // sky
    star: [["L", -.30,.46, .02,-.50, .30,.48, -.48,-.12, .50,-.16, -.30,.46]],
    sparkle: [["C", 0,-.50, .05,-.14, .12,-.07, .40,0, .12,.07, .05,.14, 0,.50, -.05,.14, -.12,.07, -.40,0, -.12,-.07, -.05,-.14, 0,-.50]],
    moon: [["C", .20,-.46, -.18,-.40, -.40,-.06, -.28,.32, .04,.48, .34,.36], ["C", .20,-.46, -.02,-.20, .0,.12, .34,.36]],
    sun: [ring(0, 0, .21), ["L", 0,-.34, .01,-.50], ["L", .25,-.25, .37,-.36], ["L", .35,.02, .50,.03], ["L", .25,.26, .36,.38], ["L", 0,.35, -.01,.50], ["L", -.25,.26, -.37,.37], ["L", -.35,.01, -.50,0], ["L", -.25,-.25, -.36,-.36]],
    planet: [ring(0, 0, .27), ["C", -.24,.10, -.50,.24, -.46,.32, -.10,.20, .30,-.06, .50,-.28, .40,-.32, .22,-.22]],
    comet: [["L", .06,.38, .24,.02, .42,.40, -.02,.16, .48,.14, .06,.38], ["L", .06,.02, -.40,-.42], ["L", .18,-.06, -.12,-.40], ["L", -.04,.16, -.48,-.18]],
    rocket: [["C", -.14,.22, -.20,-.14, 0,-.50, .20,-.14, .14,.22], ["L", -.14,.22, .14,.22], ring(0, -.12, .06), ["L", -.16,.02, -.34,.28, -.14,.20], ["L", .16,.02, .34,.28, .14,.20], ["L", -.07,.30, 0,.50, .07,.30]],
    cloud: [["C", -.32,.22, -.50,.14, -.46,-.06, -.30,-.08], ["C", -.30,-.06, -.28,-.28, -.06,-.36, .12,-.20], ["C", .10,-.20, .28,-.28, .42,-.14, .36,.02], ["C", .36,.0, .50,.02, .50,.18, .34,.22], ["L", -.33,.22, .35,.22]],
    raincloud: [["C", -.32,.08, -.50,.02, -.46,-.16, -.30,-.18], ["C", -.30,-.16, -.28,-.38, -.06,-.46, .12,-.30], ["C", .10,-.30, .28,-.38, .42,-.24, .36,-.08], ["C", .36,-.10, .50,-.08, .50,.06, .34,.08], ["L", -.33,.08, .35,.08], ["L", -.20,.20, -.26,.36], ["L", .02,.22, -.04,.42], ["L", .24,.20, .18,.36]],
    bolt: [["L", .12,-.50, -.22,.04, .04,.02, -.12,.50, .28,-.12, .02,-.10, .12,-.50]],
    snowflake: [["L", 0,-.48, 0,.48], ["L", -.42,-.24, .42,.24], ["L", -.42,.24, .42,-.24], ["L", -.12,-.40, 0,-.28, .12,-.40], ["L", -.12,.40, 0,.28, .12,.40]],
    rainbow: [["C", -.48,.28, -.40,-.14, 0,-.34, .40,-.14, .48,.28], ["C", -.32,.28, -.26,-.02, 0,-.17, .26,-.02, .32,.28], ["C", -.16,.28, -.12,.08, 0,0, .12,.08, .16,.28]],
    bird: [["C", -.48,-.16, -.30,-.30, -.10,-.16, 0,.12], ["C", 0,.12, .10,-.16, .30,-.30, .48,-.16]],
    paperplane: [["L", -.48,-.02, .48,-.40, .06,.42, -.08,.10, -.48,-.02], ["L", .48,-.40, -.08,.10], ["L", -.08,.10, -.12,.36, .02,.26]],
    // feelings
    heart: [["C", 0,.46, -.42,.04, -.44,-.28, -.20,-.42, 0,-.16], ["C", 0,-.16, .22,-.44, .46,-.26, .40,.06, -.01,.48]],
    brokenheart: [["C", -.02,.46, -.42,.04, -.44,-.28, -.22,-.42, -.03,-.20], ["C", .05,-.18, .24,-.44, .46,-.26, .40,.06, .04,.46], ["L", 0,-.20, -.10,-.02, .08,.10, -.04,.28, .03,.44]],
    tear: [["C", 0,-.46, -.22,-.02, -.18,.28, .04,.38, .22,.22, .18,-.06, 0,-.46]],
    smile: [ring(0, 0, .44), ["L", -.15,-.16, -.14,-.06], ["L", .15,-.16, .14,-.06], ["C", -.24,.10, -.10,.26, .12,.26, .25,.08]],
    frown: [ring(0, 0, .44), ["L", -.15,-.16, -.14,-.06], ["L", .15,-.16, .14,-.06], ["C", -.20,.26, -.08,.14, .10,.14, .21,.26], ["L", .20,.02, .22,.12]],
    lips: [["C", -.48,0, -.22,-.24, -.04,-.14], ["C", -.04,-.14, .20,-.26, .48,0], ["C", -.48,0, -.16,.30, .18,.28, .48,0], ["C", -.46,0, -.16,.06, 0,.0, .18,.06, .46,0]],
    eye: [["C", -.48,.04, -.24,-.22, .04,-.26, .48,.04], ["C", -.48,.04, -.20,.28, .16,.28, .48,.04], ring(0, .02, .13), ["L", -.28,-.26, -.36,-.40], ["L", 0,-.32, 0,-.48], ["L", .26,-.24, .36,-.38]],
    spiral: [["C", .02,.02, .08,-.06, -.04,-.12, -.16,.0, -.08,.18, .14,.18, .26,-.02, .16,-.26, -.10,-.34, -.34,-.16, -.36,.16, -.12,.42, .24,.40]],
    burst: [["L", -.14,-.22, -.28,-.50], ["L", .10,-.24, .16,-.52], ["L", .26,-.08, .50,-.22], ["L", .28,.14, .52,.22]],
    speed: [["L", -.50,-.24, .30,-.28], ["L", -.34,.02, .50,-.02], ["L", -.46,.28, .22,.25]],
    zzz: [["L", -.46,.12, -.20,.10, -.46,.44, -.18,.42], ["L", -.14,-.18, .10,-.20, -.12,.08, .12,.06], ["L", .18,-.46, .38,-.48, .20,-.24, .40,-.26]],
    question: [["C", -.20,-.26, -.06,-.48, .20,-.40, .20,-.14, .02,.02, 0,.20], dot(0, .42)],
    // things
    flame: [["C", 0,.46, -.30,.28, -.26,-.02, -.10,-.16, -.06,-.50, .16,-.22, .30,.12, .22,.38, 0,.46], ["C", 0,.42, -.08,.24, .04,.08, .10,.28, 0,.42]],
    note: [["C", -.10,.32, -.28,.24, -.34,.38, -.20,.46, -.08,.34], ["L", -.09,.34, -.02,-.42, .36,-.50, .30,.24], ["C", .29,.22, .12,.14, .06,.28, .18,.36, .30,.24]],
    flower: [ring(0, -.18, .08), ring(0, -.38, .10, .11), ring(.19, -.24, .11, .10), ring(.12, -.02, .10), ring(-.12, -.02, .10), ring(-.19, -.24, .11, .10), ["C", 0,.06, .03,.28, -.02,.50], ["C", 0,.34, .14,.18, .26,.22, .14,.34, 0,.36]],
    butterfly: [["L", 0,-.18, .01,.30], ["C", 0,-.10, -.20,-.44, -.48,-.34, -.40,-.02, 0,.04], ["C", 0,-.10, .20,-.44, .48,-.34, .40,-.02, 0,.04], ["C", 0,.06, -.32,.06, -.34,.36, -.12,.38, 0,.16], ["C", 0,.06, .32,.06, .34,.36, .12,.38, 0,.16], ["C", 0,-.18, -.04,-.36, -.14,-.44], ["C", 0,-.18, .04,-.36, .14,-.44]],
    crown: [["L", -.40,.32, -.48,-.24, -.20,.06, 0,-.40, .20,.06, .48,-.24, .40,.32, -.40,.32], dot(-.48, -.34), dot(0, -.50), dot(.48, -.34)],
    gem: [["L", -.26,-.32, .26,-.32, .48,-.08, 0,.44, -.48,-.08, -.26,-.32], ["L", -.48,-.08, .48,-.08], ["L", -.18,-.08, 0,.44, .18,-.08], ["L", -.18,-.08, 0,-.32, .18,-.08]],
    coin: [ring(0, 0, .44), ["C", .16,-.14, .02,-.24, -.14,-.14, -.10,.0, .12,.04, .14,.18, -.02,.24, -.16,.14], ["L", .01,-.32, -.01,.32]],
    skull: [["C", -.20,.20, -.40,.08, -.40,-.24, -.12,-.46, .16,-.46, .42,-.22, .40,.08, .20,.20], ["L", -.20,.20, -.18,.44, .18,.44, .20,.20], ring(-.15, -.06, .08), ring(.15, -.06, .08), ["L", -.03,.16, 0,.10, .03,.16], ["L", -.06,.32, -.06,.44], ["L", .07,.32, .07,.44]],
    ghost: [["C", -.32,.44, -.34,-.10, -.24,-.40, 0,-.48, .24,-.40, .34,-.10, .32,.44], ["L", -.32,.44, -.20,.30, -.10,.44, 0,.30, .11,.44, .21,.30, .32,.44], dot(-.12, -.16), dot(.12, -.16), ring(0, .02, .05, .07)],
    clock: [ring(0, 0, .44), ["L", 0,-.28, 0,.02, .20,.12], dot(0, -.36), dot(.36, 0), dot(0, .36), dot(-.36, 0)],
    phone: [["L", -.24,-.46, .22,-.47, .24,.46, -.23,.47, -.24,-.46], ["L", -.22,-.32, .22,-.33], ["L", -.22,.28, .23,.27], dot(0, .37)],
    house: [["L", -.48,-.04, 0,-.46, .48,-.04], ["L", -.34,-.12, -.34,.44, .34,.44, .34,-.12], ["L", -.10,.44, -.10,.12, .12,.12, .12,.44]],
    car: [["C", -.48,.16, -.46,-.06, -.28,-.08, -.16,-.30, .16,-.30, .28,-.08, .46,-.02, .48,.16], ["L", -.48,.16, -.36,.17], ["L", -.12,.17, .14,.17], ["L", .38,.16, .48,.16], ring(-.24, .20, .11), ring(.26, .20, .11), ["L", -.26,-.08, .26,-.08]],
    wave: [["C", -.50,.20, -.26,.14, -.14,-.22, .12,-.36, .34,-.18, .24,.0, .10,-.08], ["C", .12,-.36, -.02,.0, .20,.20, .50,.20], ["C", -.44,.40, -.28,.32, -.12,.42, .06,.32, .24,.42, .44,.34]],
    fish: [["C", .48,0, .16,-.26, -.14,-.16, -.28,.02], ["C", .48,0, .16,.28, -.14,.20, -.28,.02], ["L", -.28,.02, -.48,-.20, -.46,.24, -.28,.02], dot(.26, -.05)],
    cup: [["L", -.34,-.08, -.28,.42, .16,.42, .22,-.08, -.34,-.08], ["C", .21,.02, .44,.0, .42,.24, .18,.26], ["C", -.18,-.20, -.10,-.30, -.20,-.38, -.12,-.48], ["C", .04,-.20, .12,-.30, .02,-.38, .10,-.48]],
    wine: [["C", -.22,-.46, -.26,-.10, 0,.08, .26,-.10, .22,-.46], ["L", -.22,-.46, .22,-.46], ["L", -.24,-.22, .24,-.22], ["L", 0,.08, 0,.44], ["L", -.18,.46, .18,.45]],
    cat: [["C", -.34,-.10, -.42,.20, -.20,.40, .20,.40, .42,.20, .34,-.10], ["L", -.34,-.10, -.36,-.44, -.14,-.22, .14,-.22, .36,-.44, .34,-.10], dot(-.15, .04), dot(.15, .04), ["L", -.04,.15, .04,.15, 0,.20, -.04,.15], ["L", .24,.16, .50,.10], ["L", .24,.22, .50,.26], ["L", -.24,.16, -.50,.10], ["L", -.24,.22, -.50,.26]],
    balloon: [ring(0, -.18, .25, .30), ["L", -.05,.18, .05,.18, 0,.12, -.05,.18], ["C", 0,.18, .10,.28, -.06,.38, .03,.50]],
    bulb: [["C", -.12,.18, -.30,-.04, -.24,-.34, 0,-.46, .24,-.34, .30,-.04, .12,.18], ["L", -.12,.18, .12,.18], ["L", -.11,.29, .11,.28], ["L", -.06,.40, .06,.40], ["L", -.08,.16, -.09,-.10, 0,.0, .09,-.10, .08,.16]],
    candy: [ring(0, -.18, .28), ["C", 0,-.18, .08,-.26, -.06,-.32, -.16,-.16, -.02,-.02, .16,-.10, .18,-.26], ["L", .02,.11, .06,.50]],
    tree: [["L", 0,-.50, -.22,-.18, -.10,-.18, -.34,.18, .34,.18, .10,-.18, .22,-.18, 0,-.50], ["L", -.07,.18, -.07,.46, .07,.46, .07,.18]],
    mountain: [["L", -.50,.36, -.12,-.40, .10,.04, .22,-.14, .50,.36, -.50,.36], ["L", -.24,-.16, -.14,-.06, -.08,-.18, .0,-.14]],
    key: [ring(-.28, 0, .18), ["L", -.10,0, .48,0, .48,.18], ["L", .32,0, .32,.14]],
    shades: [["L", -.50,-.14, .50,-.14], ["C", -.44,-.14, -.42,.14, -.22,.20, -.06,.06, -.05,-.14], ["C", .05,-.14, .06,.06, .22,.20, .42,.14, .44,-.14], ["L", -.34,-.04, -.24,.06], ["L", .16,-.04, .26,.06]]
};

// [words, drawing]
const WORDS = [
    [/^(LOVE|LOVES|LOVED|LOVER|LOVERS|LOVING|HEART|HEARTS|BABY|DARLING|PYAAR|PYAR|DIL|ISHQ|MOHABBAT|AMOR|CORAZON|CORAZÓN|दिल|प्यार|इश्क़|इश्क|मोहब्बत)$/, "heart"],
    [/^(HEARTBREAK|HEARTBROKEN|HEARTACHE|GOODBYE|BROKEN|BROKE)$/, "brokenheart"],
    [/^(STAR|STARS|STARLIGHT|STARRY|SITARE|SITARA|TAARE|TARE|ESTRELLA|ESTRELLAS|तारे|सितारे)$/, "star"],
    [/^(NIGHT|NIGHTS|TONIGHT|MOON|MOONLIGHT|MIDNIGHT|DARK|DARKNESS|EVENING|CHAND|CHAAND|RAAT|RAATEIN|LUNA|NOCHE|चाँद|चांद|रात)$/, "moon"],
    [/^(SHINE|SHINES|SHINING|GLOW|GLOWING|SPARKLE|MAGIC|MAGICAL|WISH|DREAM|DREAMS|DREAMER|GLITTER|PERFECT|BRIGHT|BRIGHTER)$/, "sparkle"],
    [/^(SUN|SUNS|SUNSHINE|SUNLIGHT|SUNRISE|MORNING|SUMMER|DAY|DAYLIGHT|LIGHT|LIGHTS|WARM|SURAJ|SOL)$/, "sun"],
    [/^(WORLD|PLANET|MARS|SATURN|VENUS|JUPITER|EARTH|UNIVERSE|GALAXY|DUNIYA)$/, "planet"],
    [/^(SPACE|ROCKET|ROCKETS|LAUNCH|ASTRONAUT|SPACESHIP|MOONSHOT|BLAST)$/, "rocket"],
    [/^(COMET|METEOR|SHOOTING|COSMIC)$/, "comet"],
    [/^(SKY|SKIES|CLOUD|CLOUDS|HEAVEN|AIR|FLOAT|FLOATING|CIELO|AASMAN)$/, "cloud"],
    [/^(RAIN|RAINS|RAINING|RAINY|RAINDROPS|BAARISH|BARISH|LLUVIA|बारिश)$/, "raincloud"],
    [/^(LIGHTNING|THUNDER|ELECTRIC|ENERGY|POWER|SHOCK|STORM|STORMS|FLASH)$/, "bolt"],
    [/^(SNOW|SNOWING|WINTER|COLD|COLDER|ICE|FREEZE|FREEZING|FROZEN|CHRISTMAS)$/, "snowflake"],
    [/^(RAINBOW|RAINBOWS|COLOR|COLORS|COLOUR|COLOURS)$/, "rainbow"],
    [/^(FLY|FLYING|FLEW|BIRD|BIRDS|WINGS|FREE|FREEDOM|ANGEL|ANGELS)$/, "bird"],
    [/^(PLANE|AIRPLANE|AWAY|LEAVE|LEAVING|LETTER|LETTERS)$/, "paperplane"],
    [/^(FIRE|FIRES|BURN|BURNS|BURNING|FLAME|FLAMES|HOT|HELL|LIT|AAG)$/, "flame"],
    [/^(SAD|CRY|CRIES|CRYING|CRIED|TEAR|TEARS|LONELY|ALONE|AANSU)$/, "tear"],
    [/^(HAPPY|SMILE|SMILES|SMILING|LAUGH|LAUGHING|JOY|FUN)$/, "smile"],
    [/^(SORRY|HURT|HURTS|PAIN|UPSET)$/, "frown"],
    [/^(KISS|KISSES|KISSED|KISSING|LIPS|MOUTH|BESO|BESOS)$/, "lips"],
    [/^(EYE|EYES|SEE|SEEN|LOOK|LOOKING|WATCH|WATCHING|STARE|STARING|AANKHEIN|AANKHEN|OJOS|आँखें|आंखें)$/, "eye"],
    [/^(CRAZY|DIZZY|SPIN|SPINNING|MIND|HEAD|BRAIN|TRIP|TRIPPING|INSANE|HYPNOTIZED)$/, "spiral"],
    [/^(THINK|THINKING|IDEA|IDEAS|GENIUS)$/, "bulb"],
    [/^(WHY|WONDER|WONDERING|QUESTION|QUESTIONS)$/, "question"],
    [/^(SLEEP|SLEEPING|ASLEEP|TIRED|BED|DREAMING|LAZY)$/, "zzz"],
    [/^(DANCE|DANCES|DANCING|DANCED|SING|SINGING|SONG|SONGS|MUSIC|MELODY|RADIO|SOUND|GROOVE|NAACH|NACHO|GAANA)$/, "note"],
    [/^(FLOWER|FLOWERS|ROSE|ROSES|BLOOM|GARDEN|SPRING|BEAUTIFUL|PRETTY|PHOOL|FLOR|FLORES)$/, "flower"],
    [/^(BUTTERFLY|BUTTERFLIES|NERVOUS)$/, "butterfly"],
    [/^(KING|KINGS|QUEEN|QUEENS|CROWN|PRINCE|PRINCESS|ROYAL|ROYALTY|BOSS|RAJA|RANI)$/, "crown"],
    [/^(DIAMOND|DIAMONDS|JEWEL|JEWELS|GOLD|GOLDEN|RICH|PRECIOUS|HEERA)$/, "gem"],
    [/^(MONEY|CASH|DOLLAR|DOLLARS|PAY|PAID|COIN|COINS|PAISA|PAISE)$/, "coin"],
    [/^(DEAD|DIE|DIED|DYING|DEATH|KILL|KILLER|KILLING|BONES|GRAVE)$/, "skull"],
    [/^(GHOST|GHOSTS|HAUNT|HAUNTED|HAUNTING|SPIRIT)$/, "ghost"],
    [/^(TIME|TIMES|CLOCK|HOUR|HOURS|MINUTE|MINUTES|SECONDS|WAIT|WAITING|LATE|TOMORROW|YESTERDAY|WAQT)$/, "clock"],
    [/^(PHONE|CALL|CALLS|CALLED|CALLING|TEXT|TEXTED)$/, "phone"],
    [/^(HOME|HOUSE|GHAR|CASA|घर)$/, "house"],
    [/^(CAR|CARS|DRIVE|DRIVING|ROAD|ROADS|HIGHWAY|GAADI)$/, "car"],
    [/^(OCEAN|OCEANS|SEA|RIVER|WAVE|WAVES|BEACH|SWIM|SWIMMING|WATER|DROWN|DROWNING|SAMUNDAR)$/, "wave"],
    [/^(FISH|SHARK|SHARKS)$/, "fish"],
    [/^(COFFEE|TEA|CHAI)$/, "cup"],
    [/^(WINE|DRUNK|DRINK|DRINKS|DRINKING|CHAMPAGNE|WHISKEY)$/, "wine"],
    [/^(CAT|CATS|KITTY|KITTEN)$/, "cat"],
    [/^(BALLOON|BALLOONS|BIRTHDAY|PARTY|CELEBRATE)$/, "balloon"],
    [/^(SUGAR|CANDY|SWEET|SWEETER|SWEETEST|HONEY|CHERRY)$/, "candy"],
    [/^(TREE|TREES|FOREST|WOODS|LEAVES)$/, "tree"],
    [/^(MOUNTAIN|MOUNTAINS|HILL|HILLS|CLIMB)$/, "mountain"],
    [/^(KEY|KEYS|LOCK|LOCKED|UNLOCK)$/, "key"],
    [/^(COOL|SHADES|SUNGLASSES|SWAG)$/, "shades"],
    [/^(RUN|RUNS|RUNNING|RAN|FAST|FASTER|GO|GOING|GONE|RUSH|RACE|RIDE|CHASE|HURRY)$/, "speed"],
    [/^(SCREAM|SCREAMING|SHOUT|LOUD|LOUDER|YELL|BANG|BOOM|CRASH|HEY|ROAR|BREAK|BREAKS|BREAKING|SHATTER|SHATTERED|APART|FIGHT|FIGHTING|WAR)$/, "burst"]
];

// Name of the drawing for a cleaned (uppercase) word, or "".
function forWord(bare) {
    const w = bare.replace(/'S$/, "").replace(/IN'$/, "ING");
    for (const m of WORDS) {
        if (m[0].test(w)) return m[1];
    }
    return "";
}

export { DRAW, WORDS, forWord };
