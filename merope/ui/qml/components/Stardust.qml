import QtQuick
import QtQuick.Particles
import ".."

// Stardust motes (BRAND.md: at most 250 live, cached sprites, nothing alive at rest).
//   burst(count, x, y)   a puff at a point (defaults to the centre)
//   flow: true           a gentle stream of twinkles rising across the item (finales, empty states)
//   trail: true          glitter left behind a moving point (trailX, trailY): flights, the droplet; trailRate/s
// The ParticleSystem only runs while visible and something is alive; reduced motion turns it all off.
Item {
    id: dust
    property color color: Theme.starlight
    property bool flow: false
    property bool trail: false
    property real trailX: width / 2
    property real trailY: height / 2
    property int trailRate: 80
    property int maxMotes: 250
    readonly property string hex: String(color).replace("#", "").slice(-6)
    readonly property bool alive: visible && !Theme.reducedMotion

    function burst(count, px, py) {
        if (Theme.reducedMotion) return
        motes.running = true
        quiet.restart()
        emitter.burst(Math.min(count || 24, maxMotes), px === undefined ? width / 2 : px, py === undefined ? height / 2 : py)
    }

    onTrailChanged: if (trail && alive) { motes.running = true; quiet.stop() } else if (!trail) quiet.restart()
    onAliveChanged: if (!alive) motes.running = false
    onFlowChanged: if (flow && alive) { motes.running = true; quiet.stop() } else if (!flow) quiet.restart()

    ParticleSystem {
        id: motes
        running: dust.alive && (dust.flow || dust.trail)
    }
    Timer {  // stop the system once the last motes have faded
        id: quiet
        interval: 1800
        onTriggered: if (!dust.flow && !dust.trail) motes.running = false
    }
    ImageParticle {
        system: motes
        groups: ["mote", "glitter"]
        source: "image://merope/sprite/" + dust.hex + "/0"
        alpha: 0.9
        alphaVariation: 0.2
        entryEffect: ImageParticle.Fade
    }
    ImageParticle {
        system: motes
        groups: ["twinkle"]
        source: "image://merope/sprite/" + dust.hex + "/1"
        alpha: 1.0
        rotationVariation: 30
        entryEffect: ImageParticle.Scale
    }
    Emitter {
        id: emitter
        system: motes
        group: "mote"
        anchors.fill: parent
        enabled: false
        lifeSpan: 900
        lifeSpanVariation: 400
        size: 9
        sizeVariation: 5
        endSize: 2
        velocity: AngleDirection { angleVariation: 360; magnitude: 46; magnitudeVariation: 30 }
        acceleration: PointDirection { y: 18 }
    }
    Emitter {  // the trail: a few glitter motes every frame at the moving point, drifting down and fading
        system: motes
        group: "glitter"
        x: dust.trailX - 3
        y: dust.trailY - 3
        width: 6
        height: 6
        enabled: dust.trail && dust.alive
        emitRate: dust.trailRate
        maximumEmitted: Math.min(120, dust.maxMotes)
        lifeSpan: 700
        lifeSpanVariation: 300
        size: 7
        sizeVariation: 4
        endSize: 1
        velocity: AngleDirection { angleVariation: 360; magnitude: 10; magnitudeVariation: 8 }
        acceleration: PointDirection { y: 14; xVariation: 6 }
    }
    Emitter {
        system: motes
        group: "twinkle"
        anchors.fill: parent
        enabled: dust.flow && dust.alive
        emitRate: 6
        maximumEmitted: 40
        lifeSpan: 1400
        lifeSpanVariation: 500
        size: 12
        sizeVariation: 4
        endSize: 4
        velocity: PointDirection { y: -10; yVariation: 8; xVariation: 8 }
    }
}
