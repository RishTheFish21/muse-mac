// SPDX-License-Identifier: Apache-2.0
// swift tools/draw.swift   (from the repository root)
import AppKit
import Foundation

let number = { (value: Double) in String(format:"%.2f", value) }
let file = URL(fileURLWithPath: "RESULTS.json")
let data = try JSONSerialization.jsonObject(with: Data(contentsOf: file)) as! [String: Any]
let value = { (group: String, key: String) in ((data[group] as! [String: Any])[key] as! NSNumber).doubleValue }
let base = value("bf16","bytes"), mixed = value("mixed","bytes")
let orig = value("bf16","correct"), score = value("mixed","correct"), n = value("commonsenseqa","questions")
let width = 1720, height = 1020
let scale = CGFloat(2)
let bitmap = NSBitmapImageRep(bitmapDataPlanes:nil, pixelsWide:width, pixelsHigh:height,
    bitsPerSample:8, samplesPerPixel:4, hasAlpha:true, isPlanar:false,
    colorSpaceName:.deviceRGB, bytesPerRow:0, bitsPerPixel:0)!
NSGraphicsContext.saveGraphicsState()
NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep:bitmap)
let tr = NSAffineTransform()
tr.scale(by:scale)
tr.concat()
func rgb(_ r: CGFloat, _ g: CGFloat, _ b: CGFloat) -> NSColor {
    NSColor(srgbRed:r/255, green:g/255, blue:b/255, alpha:1)
}
let dark = rgb(25,25,24), blue = rgb(23,71,222), gray = rgb(76,76,74), line = rgb(219,218,214)
rgb(249,248,245).setFill()
NSRect(x:0,y:0,width:860,height:510).fill()
func label(_ string:String, _ x:CGFloat, _ top:CGFloat, _ size:CGFloat, _ width:CGFloat,
           _ weight:NSFont.Weight = .medium, _ color:NSColor = dark, _ alignment:CGFloat = 0) {
    let f = NSFont.systemFont(ofSize:size, weight:weight)
    let text = NSAttributedString(string:string,attributes:[.font:f,.foregroundColor:color, .kern:-size*0.018])
    let s = text.size()
    precondition(s.width <= width, "Overflow \(string) \(s.width) > \(width)")
    text.draw(at:NSPoint(x:x-alignment*s.width,y:510-top-s.height))
}
func rule(_ top: CGFloat, _ bold: Bool = false) {
    (bold ? dark : line).setFill()
    NSRect(x:32,y:510-top,width:796,height:bold ? 1.5 : 1).fill()
}
label("Original Muse BF16",32,18,22,365,.semibold,gray)
label("Muse Mixed GGUF",828,18,22,360,.semibold,blue,1)
label(number(base/1e9)+" GB",30,45,61,365,.bold)
label("→",430,57,44,80,.medium,gray,0.5)
label(number(mixed/1e9)+" GB",830,45,61,365,.bold,blue,1)
label(number(100*(1-mixed/base))+"% smaller   ·   Muse Glimmer 1.5 30B text weights",32,127,21,786,.semibold,gray)
rule(170,true)
func row(_ y:CGFloat, _ a:String,_ b:String,_ c:String,_ d:String,_ header:Bool=false) {
    let size:CGFloat = header ? 18:21
    let color = header ? gray:dark
    label(a,32,y,size,245,.semibold,color)
    label(b,422,y,size,138,.medium,color,1)
    label(c,613,y,size,174,.semibold,blue,1)
    label(d,828,y,size,203,.semibold,color,1)
}
row(181,"Development tests","Original","Mixed","Change",true)
rule(213)
row(222,"CommonsenseQA",number(100*orig/n)+"%",number(100*score/n)+"%",String(format:"%.1f%% retained",100*score/orig))
rule(258)
row(267,"WikiText-2 perplexity",number(value("bf16","perplexity")),number(value("mixed","perplexity")),"+"+number(value("mixed","perplexity")-value("bf16","perplexity")))
rule(307,true)
label("Mixed with DFlash-2   ·   M5 MacBook Air, 24 GB",32,319,19,790,.semibold,gray)
let speed=number(value("chat","median_decode_tps")), ram=number(value("chat","peak_server_gib"))
let tasks="\(Int(value("chat","correct_by_300s"))) / \(Int(value("chat","tasks")))"
for (x,name,metric) in [(32,"Median decode",speed+" tok/s"),(326,"Peak server RAM",ram+" GiB"),(619,"Correct within 5 min",tasks)] {
    label(metric,CGFloat(x),350,33,246,.bold,blue)
    label(name,CGFloat(x),393,18,214,.semibold)
}
rule(432)
label("320 questions and 96 short passages. Lower perplexity is better.",32,445,16.5,795,.regular,gray)
label("Chat used a separate 1.88 GB draft. Peak includes the draft and excludes macOS.",32,470,16.5,795,.regular,gray)
NSGraphicsContext.restoreGraphicsState()
try bitmap.representation(using:.png,properties:[:])!.write(to:URL(fileURLWithPath:"muse-results.png"))
