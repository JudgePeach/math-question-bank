@file:Suppress("DEPRECATION")
package local.mathbank.link

import android.app.Activity
import android.content.Intent
import android.graphics.Color
import android.graphics.BitmapFactory
import android.graphics.Bitmap
import android.graphics.Matrix
import android.hardware.Camera
import android.os.Bundle
import android.view.*
import android.widget.*
import com.google.zxing.*
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.qrcode.QRCodeReader
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.math.abs

/** Camera frames stay on this device. Only the explicit capture action returns a photo. */
class ScanActivity: Activity(), SurfaceHolder.Callback {
    private var camera:Camera?=null
    private lateinit var preview:SurfaceView
    private val worker=Executors.newSingleThreadExecutor()
    private val reading=AtomicBoolean(false)
    private var live=false
    private val photo by lazy{intent.getBooleanExtra("photo",false)}
    private var rotation=0
    override fun onCreate(state:Bundle?){
        super.onCreate(state)
        val screen=LinearLayout(this)
        screen.orientation=LinearLayout.VERTICAL
        screen.gravity=Gravity.CENTER
        screen.setBackgroundColor(Color.rgb(13,30,52))
        val density=resources.displayMetrics.density
        fun dp(x:Int)=(x*density).toInt()
        val title=TextView(this).apply{
            gravity=Gravity.CENTER
            text=if(photo)"对准一道数学题，拍完后先预览" else "将电脑上的二维码完整放入取景框"
            setTextColor(Color.WHITE)
            textSize=17f
            setPadding(dp(16),dp(30),dp(16),dp(26))
        }
        screen.addView(title)
        val size=minOf(resources.displayMetrics.widthPixels-dp(36), (resources.displayMetrics.heightPixels-dp(215))*3/4).coerceAtLeast(dp(120))
        preview=SurfaceView(this)
        preview.holder.addCallback(this)
        screen.addView(preview,LinearLayout.LayoutParams(size,size*4/3))
        val bar=LinearLayout(this)
        bar.orientation=LinearLayout.HORIZONTAL
        bar.gravity=Gravity.CENTER
        bar.addView(Button(this).apply{
            text=if(photo)"取消" else "返回手动输入"
            setOnClickListener { finish() }
        }, LinearLayout.LayoutParams(-2,dp(52)).apply{topMargin=dp(20)})
        if(photo)bar.addView(Button(this).apply{
            text="拍摄题目"
            setOnClickListener{ capture(this) }
        },LinearLayout.LayoutParams(-2,dp(52)).apply{topMargin=dp(20);leftMargin=dp(20)})
        screen.addView(bar)
        setContentView(screen)
    }
    override fun surfaceCreated(holder:SurfaceHolder){start()}
    override fun surfaceDestroyed(holder:SurfaceHolder){stop()}
    override fun surfaceChanged(h:SurfaceHolder,format:Int,w:Int,height:Int){}
    override fun onResume(){super.onResume();live=true;start()}
    override fun onPause(){live=false;stop();super.onPause()}
    override fun onDestroy(){worker.shutdownNow();super.onDestroy()}
    private fun stop(){
        camera?.run{runCatching{setPreviewCallback(null);stopPreview()};release()}
        camera=null
    }
    private fun capture(button:Button){
        val device=camera?:return
        button.isEnabled=false
        try{
            device.takePicture(null,null){bytes,_->
                if(live && !isFinishing) worker.execute{
                    try{
                        val src=BitmapFactory.decodeByteArray(bytes,0,bytes.size)
                        val oriented=Bitmap.createBitmap(src,0,0,src.width,src.height,Matrix().apply{postRotate(rotation.toFloat())},true)
                        cacheDir.resolve("capture.jpg").outputStream().use{
                            check(oriented.compress(Bitmap.CompressFormat.JPEG,88,it))
                        }
                        runOnUiThread{ if(live && !isFinishing){setResult(RESULT_OK);finish()} }
                    }catch(_:Exception){runOnUiThread{setResult(RESULT_CANCELED,Intent().putExtra("camera",true));finish()}}
                }
            }
        }catch(_:Exception){setResult(RESULT_CANCELED,Intent().putExtra("camera",true));finish()}
    }
    private fun start(){
        if(!live || camera!=null || !preview.holder.surface.isValid)return
        try {
            val info=Camera.CameraInfo()
            val index=(0 until Camera.getNumberOfCameras()).firstOrNull{
                Camera.getCameraInfo(it,info);info.facing==Camera.CameraInfo.CAMERA_FACING_BACK
            }?:0
            Camera.getCameraInfo(index,info)
            val c=Camera.open(index)
            camera=c
            val params=c.parameters
            val size=params.supportedPreviewSizes.minByOrNull{
                abs(it.width-960)+abs(it.height-720)+abs(it.width*3-it.height*4)
            }!!
            params.setPreviewSize(size.width,size.height)
            if(photo){
                rotation=info.orientation
                params.supportedPictureSizes.minByOrNull{
                    abs(it.width-1920)+abs(it.height-1440)+abs(it.width*3-it.height*4)
                }?.let{params.setPictureSize(it.width,it.height)}
            }
            if(params.supportedFocusModes?.contains(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE)==true)
                params.focusMode=Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE
            c.parameters=params
            c.setDisplayOrientation(info.orientation)
            c.setPreviewDisplay(preview.holder)
            if(!photo)c.setPreviewCallback { bytes,_ ->
                if(live && bytes!=null && reading.compareAndSet(false,true)){
                    worker.execute{
                        try{
                            val y=PlanarYUVLuminanceSource(bytes,size.width,size.height,0,0,size.width,size.height,false)
                            val text=QRCodeReader().decode(BinaryBitmap(HybridBinarizer(y))).text
                            runOnUiThread{
                                if(live && !isFinishing){
                                    setResult(RESULT_OK,Intent().putExtra("code",text.take(2048)));finish()
                                }
                            }
                        }catch(_:ReaderException){ /* keep scanning */ }
                        finally{reading.set(false)}
                    }
                }
            }
            c.startPreview()
        } catch(_:Exception){
            stop()
            setResult(RESULT_CANCELED,Intent().putExtra("camera",true))
            finish()
        }
    }
}
