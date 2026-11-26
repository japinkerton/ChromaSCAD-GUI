// ChromaSCAD demo: a three-color badge with an inlaid disc and raised text.
// Preview everything with CC_COLOR = 0, or render one color at a time with 1..3.

/* [Badge] */
//Width and depth of the square badge (mm)
BADGE_SIZE = 40;

//Thickness of the base plate (mm). The inlay pocket is cut into this, so keep it at least INLAY_DEPTH + 0.6
BASE_THICK = 3;


/* [Inlay] */
//Inlay disc diameter as a fraction of BADGE_SIZE (0.8 = 80% of the badge width)
INLAY_RATIO = 0.8;

//How deep the inlay disc sits in the base plate (mm). The disc's top is flush with the base
INLAY_DEPTH = 1;


/* [Label] */
//Text raised on top of the inlay
LABEL_TEXT = "CS";

//Letter height as a fraction of BADGE_SIZE
LABEL_RATIO = 0.3;

//How far the text stands above the badge (mm)
LABEL_HEIGHT = 1;


/* [Color Control] */
//This section is used to automatically render colors separately.  You shouldn't need to touch these values.
CC_COLOR_COUNT = 3;

//0 renders all colors.  Individual colors can be rendered separately by setting this to each index up to CC_COLOR_COUNT
CC_COLOR = 0;


/* [Hidden] */
//DO NOT EDIT BELOW HERE

//Diameter of the inlay disc and its pocket
inlayDiameter = BADGE_SIZE * INLAY_RATIO;

//Thickness of base plate left under the inlay pocket
pocketFloor = BASE_THICK - INLAY_DEPTH;

assert(INLAY_RATIO > 0 && INLAY_RATIO < 1, "INLAY_RATIO must be between 0 and 1 so the disc fits inside the badge");
assert(INLAY_DEPTH > 0, "INLAY_DEPTH must be greater than 0");
assert(pocketFloor >= 0.6, "The inlay pocket leaves less than 0.6 mm of base under it: increase BASE_THICK or reduce INLAY_DEPTH");
assert(LABEL_HEIGHT > 0, "LABEL_HEIGHT must be greater than 0");

$fn = 200;

//The square base plate, without its pocket
module basePlate()
{
    cube([BADGE_SIZE, BADGE_SIZE, BASE_THICK]);
}

//The inlay disc in place. extra lengthens it upward so it can be used to cut its own pocket
module inlayDisc(extra = 0)
{
    translate([BADGE_SIZE / 2, BADGE_SIZE / 2, pocketFloor])
    {
        cylinder(h = INLAY_DEPTH + extra, d = inlayDiameter);
    }
}

//The label text standing on top of the badge
module labelText()
{
    translate([BADGE_SIZE / 2, BADGE_SIZE / 2, BASE_THICK])
    {
        linear_extrude(height = LABEL_HEIGHT)
        {
            text(LABEL_TEXT, size = BADGE_SIZE * LABEL_RATIO, halign = "center", valign = "center");
        }
    }
}

module build()
{
    if (CC_COLOR == 0 || CC_COLOR == 1)
    {
        color("red")
        {
            difference()
            {
                basePlate();
                inlayDisc(extra = 1);
            }
        }
    }
    if (CC_COLOR == 0 || CC_COLOR == 2)
    {
        color("blue")
        {
            inlayDisc();
        }
    }
    if (CC_COLOR == 0 || CC_COLOR == 3)
    {
        color("yellow")
        {
            labelText();
        }
    }
}

build();
